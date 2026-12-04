"""账号管理：CRUD + 代理一对一绑定。"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

import json
import logging
import hashlib

from sqlalchemy import text

from app.core.deps import get_db
from app.core.oci_factory import build_client_for_account
from app.core.redis_client import get_sync_redis
from app.core.security import encrypt_text
from app.models.models import Account, Proxy, SnipeTask
from app.schemas.schemas import (
    AccountCreate, AccountOut, AccountUpdate, BindProxyIn,
    BatchImportRequest, BatchImportResponse, BatchImportFail,
)

logger = logging.getLogger(__name__)

# 区域转城市名映射（用于自动生成自定义名称）
_REGION_CITY_MAP = {
    "phoenix": "Phoenix", "sanjose": "SanJose", "ashburn": "Ashburn",
    "chicago": "Chicago", "seoul": "Seoul", "tokyo": "Tokyo",
    "osaka": "Osaka", "singapore": "Singapore", "sydney": "Sydney",
    "mumbai": "Mumbai", "hyderabad": "Hyderabad", "melbourne": "Melbourne",
    "chuncheon": "Chuncheon", "frankfurt": "Frankfurt", "paris": "Paris",
    "london": "London", "cardiff": "Cardiff", "amsterdam": "Amsterdam",
    "milan": "Milan", "madrid": "Madrid", "stockholm": "Stockholm",
    "zurich": "Zurich", "toronto": "Toronto", "montreal": "Montreal",
    "saopaulo": "SaoPaulo", "santiago": "Santiago", "vinhedo": "Vinhedo",
    "abudhabi": "AbuDhabi", "dubai": "Dubai", "jeddah": "Jeddah",
    "monterrey": "Monterrey", "valparaiso": "Valparaiso", "bogota": "Bogota",
    "marseille": "Marseille", "batam": "Batam", "jerusalem": "Jerusalem",
    "turin": "Turin", "kulai": "Kulai", "queretaro": "Queretaro",
    "casablanca": "Casablanca", "riyadh": "Riyadh", "johannesburg": "Johannesburg",
    "jovanovac": "Jovanovac",
}


def region_to_city(region: str) -> str:
    """区域名转城市名：us-phoenix-1 -> Phoenix，用于自动生成自定义名称。"""
    parts = (region or "").split("-")
    city_key = parts[1].lower() if len(parts) >= 2 else ""
    return _REGION_CITY_MAP.get(city_key, city_key.capitalize() or "OCI")


def generate_account_name(region: str, db) -> str:
    """自动生成自定义名称：{城市}-{日期}{序号}，如 Phoenix-2026101201。

    同一城市同一天重复时序号自动递增（01、02...）。
    """
    from datetime import datetime
    from app.models.models import Account
    city = region_to_city(region)
    date_str = datetime.now().strftime("%Y%m%d")
    prefix = f"{city}-{date_str}"
    # 查已有同前缀的最大序号
    existing = db.query(Account.name).filter(Account.name.like(f"{prefix}%")).all()
    max_seq = 0
    for (name,) in existing:
        suffix = name[len(prefix):]
        if suffix.isdigit():
            max_seq = max(max_seq, int(suffix))
    return f"{prefix}{max_seq + 1:02d}"
# 与 app.services.instances.CACHE_PREFIX 保持一致（实例列表缓存 key 前缀）
_INSTANCE_CACHE_PREFIX = "instances:"

router = APIRouter()

def _to_out(account: Account) -> AccountOut:
    return AccountOut.model_validate(account)

def _instance_counts_from_cache() -> dict:
    """从 Redis 实例缓存统计各账号实例数。

    缓存 key 含不同 filter 会有多个，同一实例可能重复出现，用 instance_id 去重。
    Redis 不可用或无缓存时返回空 dict（前端显示 0），绝不抛异常。"""
    counts = {}
    try:
        r = get_sync_redis()
        if r is None:
            return counts
        seen = set()
        for key in r.scan_iter(match=_INSTANCE_CACHE_PREFIX + "*", count=200):
            try:
                raw = r.get(key)
                if not raw:
                    continue
                data = json.loads(raw)
                for item in data.get("items", []):
                    iid = item.get("instance_id")
                    aid = item.get("account_id")
                    if iid and aid and iid not in seen:
                        seen.add(iid)
                        counts[aid] = counts.get(aid, 0) + 1
            except Exception:
                continue
    except Exception as e:
        logger.warning("读取实例缓存统计失败：%s", e)
    return counts


def _snipe_status_map(db: Session) -> dict:
    """各账号抢机任务状态：running 优先于 paused，其余为 none。"""
    rows = (
        db.query(SnipeTask.account_id, SnipeTask.status)
        .filter(SnipeTask.status.in_(["running", "paused"]))
        .all()
    )
    status_map = {}
    for account_id, status in rows:
        if account_id not in status_map or status == "running":
            status_map[account_id] = status
    return status_map


@router.get("", response_model=list[AccountOut])
def list_accounts(db: Session = Depends(get_db)):
    accounts = db.query(Account).order_by(Account.id.desc()).all()
    counts = _instance_counts_from_cache()
    snipe_map = _snipe_status_map(db)
    result = []
    for a in accounts:
        out = _to_out(a)
        out.instance_count = counts.get(a.id, 0)
        out.snipe_task_status = snipe_map.get(a.id, "none")
        result.append(out)
    return result

def _auto_assign_proxy(db: Session) -> "int | None":
    """找第一个未被绑定的代理 id，没有则返回 None（直连）。"""
    proxy = (
        db.query(Proxy)
        .outerjoin(Account, Account.proxy_id == Proxy.id)
        .filter(Account.id.is_(None))
        .order_by(Proxy.id)
        .first()
    )
    return proxy.id if proxy else None


def _create_account_core(data: AccountCreate, db: Session) -> Account:
    """创建账号的核心逻辑（单账号和批量导入共用）。

    抛 HTTPException 表示失败，调用方负责捕获。
    """
    # 别名留空时按 {城市}-{日期} 自动生成，如 Phoenix-20261008
    name = (data.name or "").strip()
    if not name:
        from datetime import datetime
        region_city = {
            "us-phoenix-1": "Phoenix", "us-ashburn-1": "Ashburn",
            "us-sanjose-1": "SanJose", "ap-tokyo-1": "Tokyo",
            "ap-osaka-1": "Osaka", "ap-seoul-1": "Seoul",
            "eu-frankfurt-1": "Frankfurt", "uk-london-1": "London",
        }
        city = region_city.get((data.region or "").strip(), (data.region or "Unknown"))
        date_str = datetime.now().strftime("%Y%m%d")
        base = f"{city}-{date_str}"
        # 避免重名，加后缀
        name = base
        idx = 2
        while db.query(Account).filter(Account.name == name).first():
            name = f"{base}-{idx}"
            idx += 1
        data.name = name
    if "PRIVATE KEY" not in data.private_key:
        raise HTTPException(status_code=400, detail="private_key 看起来不是 PEM 私钥")
    try:
        private_key_enc = encrypt_text(data.private_key)
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))
    # 代理分配：未指定时自动分配第一个未使用的代理，没有则直连
    proxy_id = data.proxy_id
    if proxy_id is None:
        proxy_id = _auto_assign_proxy(db)
    # 新建时直接绑定代理：检查代理存在且未被其他账号占用
    if proxy_id is not None:
        proxy = db.get(Proxy, proxy_id)
        if not proxy:
            raise HTTPException(status_code=404, detail="代理不存在")
        if proxy.account is not None:
            raise HTTPException(
                status_code=400,
                detail=f"该代理已被账号「{proxy.account.name}」绑定（单API单代理，一代理只能绑一个账号）",
            )
    account = Account(
        name=data.name,
        tenancy_ocid=data.tenancy_ocid.strip(),
        user_ocid=data.user_ocid.strip(),
        fingerprint=data.fingerprint.strip(),
        private_key_enc=private_key_enc,
        region=data.region.strip(),
        compartment_ocid=data.compartment_ocid.strip(),
        remark=data.remark,
        proxy_id=proxy_id,
    )
    db.add(account)
    db.commit()
    db.refresh(account)
    return account


async def _auto_detect_account_info(account: Account, db: Session):
    """导入后自动识别账号信息：类型 + 注册时间 + 租户名（失败不抛异常）。

    API 能正常返回数据即证明密钥有效，状态直接标为正常，
    不用等用户手动跑存活检查。
    """
    try:
        client = build_client_for_account(account)
        try:
            info = await client.get_account_info()
            if info.get("account_type"):
                account.account_type = info["account_type"]
            if info.get("registered_at"):
                account.registered_at = info["registered_at"]
            tenancy_name = await client.get_tenancy_name()
            if tenancy_name:
                account.tenancy_name = tenancy_name
            # 能读到数据说明密钥有效
            account.status = "healthy"
            db.commit()
        finally:
            await client.aclose()
    except Exception as e:
        logger.warning("账号 %s 自动识别信息失败：%s", account.id, str(e)[:100])


@router.post("", response_model=AccountOut)
async def create_account(data: AccountCreate, db: Session = Depends(get_db)):
    # 自定义名称为空时先用临时名，拿到 id 后按 {城市}-{日期}{序号} 生成
    use_auto_name = not (data.name or "").strip()
    if use_auto_name:
        data.name = "tmp-single"
    account = _create_account_core(data, db)
    if use_auto_name:
        account.name = generate_account_name(account.region, db)
        db.commit()
        db.refresh(account)
    # 导入后自动识别账号类型和注册时间
    await _auto_detect_account_info(account, db)
    db.refresh(account)
    return _to_out(account)


def _parse_oci_config(config_text: str) -> dict:
    """解析 ~/.oci/config 文本，返回 {user, fingerprint, tenancy, region}。

    取 [DEFAULT] 段（无段头时整段视为 DEFAULT），抛 ValueError 表示解析失败。
    """
    import configparser
    import io

    text = config_text.strip()
    if not text:
        raise ValueError("config 内容为空")
    parser = configparser.ConfigParser()
    # 无段头时补一个 [DEFAULT] 段头
    if not text.lstrip().startswith("["):
        text = "[DEFAULT]\n" + text
    try:
        parser.read_file(io.StringIO(text))
    except Exception as e:
        raise ValueError(f"config 解析失败：{e}")
    # 注意：configparser 的 DEFAULT 是特殊段，has_section("DEFAULT") 恒为 False，
    # 但 parser.defaults() 可读到；其他命名段用 sections()[0]
    if parser.defaults():
        kv = {k.lower(): v.strip() for k, v in parser.defaults().items()}
    elif parser.sections():
        kv = {k.lower(): v.strip() for k, v in parser.items(parser.sections()[0])}
    else:
        raise ValueError("config 中没有有效段")
    missing = [k for k in ("user", "fingerprint", "tenancy") if not kv.get(k)]
    if missing:
        raise ValueError(f"config 缺少字段：{', '.join(missing)}")
    region = kv.get("region", "ap-seoul-1")
    # region 可能是 oc1.ap-seoul-1 格式，取最后一段
    region = region.split(".")[-1].strip()
    return {
        "user_ocid": kv["user"],
        "fingerprint": kv["fingerprint"],
        "tenancy_ocid": kv["tenancy"],
        "region": region or "ap-seoul-1",
    }


@router.post("/batch-import", response_model=BatchImportResponse)
async def batch_import_accounts(data: BatchImportRequest, db: Session = Depends(get_db)):
    """快速保存账户，再由 Celery 独立识别 OCI 信息；不等待外部网络调用。"""
    from app.workers.account_tasks import detect_imported_account

    created: list[int] = []
    failed: list[dict] = []
    skipped: list[int] = []
    queue_failed: list[int] = []

    for idx, item in enumerate(data.accounts):
        name = (item.name or "").strip()
        try:
            cfg = _parse_oci_config(item.config_text)
            # 同一租户、用户及密钥指纹是同一 API 身份；不同指纹允许并存。
            identity = (cfg["tenancy_ocid"], cfg["user_ocid"], cfg["fingerprint"])
            # PostgreSQL 事务级 advisory lock：避免并发批量请求先后均判断“不存在”。
            # _create_account_core 内部 commit 会释放锁，等待方随后可以读到新账户。
            if db.bind.dialect.name == "postgresql":
                key_bytes = hashlib.sha256("\0".join(identity).encode()).digest()[:8]
                lock_key = int.from_bytes(key_bytes, "big", signed=True)
                db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock_key})
            existing = db.query(Account.id).filter(
                Account.tenancy_ocid == identity[0],
                Account.user_ocid == identity[1],
                Account.fingerprint == identity[2],
            ).first()
            if existing:
                skipped.append(existing[0])
                db.rollback()  # 释放可能持有的 advisory lock
                continue

            use_auto_name = not name
            if use_auto_name:
                name = f"tmp-{idx}"
            account_data = AccountCreate(
                name=name,
                tenancy_ocid=identity[0],
                user_ocid=identity[1],
                fingerprint=identity[2],
                private_key=item.private_key.strip(),
                region=cfg["region"],
            )
            account = _create_account_core(account_data, db)
            if use_auto_name:
                account.name = generate_account_name(cfg["region"], db)
                db.commit()
            account_id = account.id
            created.append(account_id)  # 已提交即算成功，与后台识别结果分离
            try:
                detect_imported_account.delay(account_id)
            except Exception:
                # 不允许队列故障将已提交账户误报为导入失败。
                logger.exception("账号 %s 已保存，但自动识别任务未能入队", account_id)
                queue_failed.append(account_id)
        except HTTPException as e:
            db.rollback()
            failed.append({"name": name or f"第{idx + 1}个", "error": str(e.detail)})
        except ValueError as e:
            db.rollback()
            failed.append({"name": name or f"第{idx + 1}个", "error": str(e)})
        except Exception:
            db.rollback()
            logger.exception("批量导入第 %d 个账号异常", idx + 1)
            failed.append({"name": name or f"第{idx + 1}个", "error": "账户保存失败，请检查服务端日志"})
    return BatchImportResponse(
        created=created,
        failed=[BatchImportFail(**f) for f in failed],
        skipped=skipped,
        queue_failed=queue_failed,
    )

@router.get("/{account_id}", response_model=AccountOut)
def get_account(account_id: int, db: Session = Depends(get_db)):
    account = db.get(Account, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="账号不存在")
    return _to_out(account)

@router.put("/{account_id}", response_model=AccountOut)
def update_account(account_id: int, data: AccountUpdate, db: Session = Depends(get_db)):
    account = db.get(Account, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="账号不存在")
    if data.name is not None:
        account.name = data.name
    if data.region is not None:
        account.region = data.region.strip()
    if data.compartment_ocid is not None:
        account.compartment_ocid = data.compartment_ocid.strip()
    if data.remark is not None:
        account.remark = data.remark
    if data.cost is not None:
        account.cost = data.cost
    # registered_at 用 fields_set 区分"没传"和"显式传 null（清空）"
    if "registered_at" in data.model_fields_set:
        account.registered_at = data.registered_at
    if data.account_type is not None:
        account.account_type = data.account_type
        # 用户手动设置过账号类型：打上锁定标记，存活检查不再自动覆盖
        account.account_type_manual = True
    if data.private_key:
        if "PRIVATE KEY" not in data.private_key:
            raise HTTPException(status_code=400, detail="private_key 看起来不是 PEM 私钥")
        try:
            account.private_key_enc = encrypt_text(data.private_key)
        except RuntimeError as e:
            raise HTTPException(status_code=500, detail=str(e))
    db.commit()
    db.refresh(account)
    return _to_out(account)

@router.delete("/{account_id}")
def delete_account(account_id: int, db: Session = Depends(get_db)):
    account = db.get(Account, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="账号不存在")
    # TODO(M3)：删除前检查是否有运行中的抢机任务，有则拒绝
    name = account.name
    db.delete(account)
    db.commit()
    return {"ok": True}

@router.post("/{account_id}/redetect", response_model=AccountOut)
async def redetect_account(account_id: int, db: Session = Depends(get_db)):
    """强制重新识别账号类型和注册时间（清除手动锁定标记）。"""
    account = db.get(Account, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="账号不存在")
    # 清除手动锁定，允许自动覆盖
    account.account_type_manual = False
    db.commit()
    await _auto_detect_account_info(account, db)
    db.refresh(account)
    return account


@router.post("/{account_id}/bind-proxy", response_model=AccountOut)
def bind_proxy(account_id: int, data: BindProxyIn, db: Session = Depends(get_db)):
    """绑定代理（一账号一代理）。proxy_id 为 null 时解绑。"""
    account = db.get(Account, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="账号不存在")
    if data.proxy_id is not None:
        proxy = db.get(Proxy, data.proxy_id)
        if not proxy:
            raise HTTPException(status_code=404, detail="代理不存在")
        if proxy.account is not None and proxy.account.id != account.id:
            raise HTTPException(
                status_code=400,
                detail=f"该代理已被账号「{proxy.account.name}」绑定（单API单代理，一代理只能绑一个账号）",
            )
        account.proxy_id = proxy.id
        detail = f"账号 {account.name} 绑定代理 {proxy.name}"
    else:
        account.proxy_id = None
        detail = f"账号 {account.name} 解绑代理"
    db.commit()
    db.refresh(account)
    return _to_out(account)
