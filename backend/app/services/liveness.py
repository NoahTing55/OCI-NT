"""存活检查服务：错误分类 + 状态变更通知（TG）。

状态分类：
- healthy：200，账号正常
- key_invalid：401，密钥失效（指纹/私钥不对）
- forbidden：403，权限不足
- not_found：404，用户不存在
- network_error：超时 / 连接失败 / 代理故障
- unknown_error：其他异常
"""
import asyncio
import logging
from datetime import datetime

import httpx
from sqlalchemy.orm import Session

from app.core import telegram
from app.core.deps import SessionLocal
from app.core.oci_factory import build_client_for_account, build_proxy_url
from app.models.models import Account

# build_proxy_url 从 oci_factory 重新导出，保持旧引用兼容
__all__ = ["build_proxy_url", "check_account_liveness", "check_all_accounts", "STATUS_TEXT"]

logger = logging.getLogger(__name__)

STATUS_TEXT = {
    "healthy": "正常",
    "key_invalid": "密钥失效",
    "forbidden": "权限不足",
    "not_found": "用户不存在",
    "network_error": "网络或代理异常",
    "unknown_error": "未知异常",
    "unchecked": "未检查",
}


def _classify(status_code, err, has_proxy=False):
    if status_code == 200:
        return "healthy", "账号正常"
    if status_code == 401:
        return "key_invalid", "密钥失效（请检查指纹/私钥是否匹配）"
    if status_code == 403:
        return "forbidden", "权限不足（用户策略不允许）"
    if status_code == 404:
        return "not_found", "用户不存在"
    if status_code is None:
        if err == "timeout":
            return "network_error", "连接超时（代理或 OCI 接口响应慢，请检查代理是否在线）" if has_proxy else "连接超时（OCI 接口响应慢，请稍后重试）"
        if err == "connect":
            return "network_error", "代理连接失败，请检查代理是否在线" if has_proxy else "网络连接失败，请检查服务器网络"
        return "network_error", "网络异常（%s）" % err
    return "unknown_error", "未知异常（HTTP %s）" % status_code


async def check_account_liveness(db: Session, account_id: int) -> dict:
    account = db.get(Account, account_id)
    if not account:
        return {
            "account_id": account_id,
            "name": "",
            "status": "unknown_error",
            "status_code": None,
            "message": "账号不存在",
        }
    old_status = account.status
    account_name = account.name
    account_region = account.region
    has_proxy = bool(account.proxy_id)

    try:
        client = build_client_for_account(account)
    except ValueError as e:
        # 私钥解密失败（MASTER_KEY 不对或数据损坏）
        account.status = "unknown_error"
        account.last_check_at = datetime.utcnow()
        db.commit()
        return {
            "account_id": account.id,
            "name": account.name,
            "status": "unknown_error",
            "status_code": None,
            "message": "私钥解密失败：%s" % e,
        }

    # OCI calls must not hold a checked-out DB connection while waiting on the network.
    # Session.close() releases the transaction and the same Session can be reused later.
    db.close()

    status_code = None
    err = None
    acct_info = {"account_type": None, "registered_at": None, "tenancy_name": None}

    async def _probe_once() -> bool:
        """单次探测。拿到 OCI 的明确 HTTP 答复（2xx/4xx 均算，不重试）返回 True；
        网络层失败（超时/代理故障）返回 False，可重试。"""
        nonlocal status_code, err, acct_info
        status_code = None
        err = None
        try:
            resp = await client.get_user()
            status_code = resp.status_code
            err = None
            # 存活检查顺带识别账号信息（类型+注册时间+租户名，失败不影响主流程）
            # 账号类型：区域订阅接口探测优先（200 → upgraded，404/403 → free），异常回退 shapes 逻辑
            if status_code == 200:
                try:
                    logger.info("账号 %s 开始识别账号信息", account.name)
                    acct_info = await client.get_account_info()
                    # 租户名：调 tenancies 接口取 name，失败不影响
                    try:
                        acct_info["tenancy_name"] = await client.get_tenancy_name()
                    except Exception:
                        pass
                    logger.info("账号 %s 账号信息：%s", account.name, acct_info)
                except Exception:
                    logger.warning("账号 %s 识别账号信息异常", account.name, exc_info=True)
            return True
        except httpx.TimeoutException:
            err = "timeout"
        except (httpx.ConnectError, httpx.ProxyError):
            err = "connect"
        except Exception as e:
            err = "exception:" + type(e).__name__
            logger.exception("账号 %s 检查异常", account.name)
        return False

    try:
        answered = await _probe_once()
        if answered and status_code == 401:
            # A single transient/incorrect 401 must not mark a working key invalid.
            await asyncio.sleep(2)
            answered = await _probe_once()
            if status_code != 401:
                logger.warning("账号 %s 首次返回 401，复核结果为 %s（%s）",
                               account_name, status_code, err)
        if not answered:
            # 网络/代理异常时等 5 秒重试一次：代理偶发抽风不应直接标 ❌
            # 并触发 TG 状态变更通知（401/403/404 是明确答复，不重试）
            first_err = err
            await asyncio.sleep(5)
            answered = await _probe_once()
            if answered:
                logger.info("账号 %s 首次探测失败（%s），重试后拿到答复", account.name, first_err)
            else:
                logger.info(
                    "账号 %s 两次探测均失败（%s / %s），按网络异常定性",
                    account.name, first_err, err,
                )
    finally:
        await client.aclose()

    new_status, message = _classify(status_code, err, has_proxy=has_proxy)
    # Re-fetch after network I/O; do not write through a detached ORM object.
    account = db.get(Account, account_id)
    if account is None:
        return {"account_id": account_id, "name": account_name, "status": "unknown_error",
                "status_code": None, "message": "检查期间账号已删除"}
    account.status = new_status
    account.last_check_at = datetime.utcnow()
    # 账号类型：用户手动锁定过则不再自动覆盖
    if acct_info["account_type"] and not account.account_type_manual:
        account.account_type = acct_info["account_type"]
    # 根 compartment timeCreated 即账号注册时间；用户手动填过的优先保留
    if acct_info["registered_at"] and not account.registered_at:
        account.registered_at = acct_info["registered_at"]
    # 租户名：有值就更新
    if acct_info.get("tenancy_name"):
        account.tenancy_name = acct_info["tenancy_name"]
    db.commit()
    logger.info("账号「%s」存活检查：%s（%s）", account.name, STATUS_TEXT[new_status], message)

    # 状态变更 → TG 推送（通知渠道只保留 TG；调用点已留好）
    if old_status != new_status and old_status != "unchecked":
        await telegram.send_message(
            "【账号状态变更】" + account.name + "\n"
            + STATUS_TEXT.get(old_status, old_status) + " → " + STATUS_TEXT[new_status]
            + "\n" + message
        )

    return {
        "account_id": account.id,
        "name": account.name,
        "region": account.region,
        "account_type": account.account_type,
        "status": new_status,
        "status_code": status_code,
        "message": message,
    }


async def check_all_accounts(db: Session) -> list:
    """全量检查（定时任务与一键检查共用）。

    按代理分组：同一出口 IP 的账号串行检查、间隔 30 秒（避免 429 限流）；
    不同代理（不同出口 IP）的账号并行检查。直连账号（proxy_id 为空）
    共用服务器 IP，归为同一组串行检查。
    """
    import asyncio
    from collections import defaultdict

    accounts = db.query(Account.id, Account.proxy_id).order_by(Account.id).all()
    groups = defaultdict(list)
    for account_id, proxy_id in accounts:
        groups[proxy_id].append(account_id)
    # Release the parent session before potentially minutes of OCI network activity.
    db.rollback()
    # The SQLAlchemy QueuePool defaults to 5+10 connections; cap concurrent probes.
    semaphore = asyncio.Semaphore(6)

    async def _check_group(group_accounts: list) -> list:
        group_results = []
        for i, account_id in enumerate(group_accounts):
            if i > 0:
                await asyncio.sleep(30)
            async with semaphore:
                # Each account gets a separate session; one failure must not cancel peers.
                group_db = SessionLocal()
                try:
                    group_results.append(await check_account_liveness(group_db, account_id))
                except Exception:
                    logger.exception("账号 %s 批量存活检查异常", account_id)
                    group_results.append({"account_id": account_id, "name": "", "status": "unknown_error",
                                          "status_code": None, "message": "检查发生内部异常（原状态未更改）"})
                finally:
                    group_db.close()
        return group_results

    nested = await asyncio.gather(*(_check_group(g) for g in groups.values()))
    return [r for group_results in nested for r in group_results]
