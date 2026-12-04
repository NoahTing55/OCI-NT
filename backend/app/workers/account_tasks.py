"""批量导入后的 OCI 信息识别：任务只传 account_id，绝不向队列发送私钥。"""
import asyncio
import logging

from app.core.deps import SessionLocal
from app.core.oci_factory import build_client_for_account
from app.models.models import Account
from app.workers.celery_app import celery

logger = logging.getLogger(__name__)


async def _detect(account_id: int) -> None:
    # 每次任务单独创建 Session，不能使用 FastAPI HTTP 请求的 Session。
    db = SessionLocal()
    client = None
    try:
        account = db.get(Account, account_id)
        if account is None:
            logger.info("自动识别已跳过不存在的账号 %s", account_id)
            return
        client = build_client_for_account(account)
        # 构造 OCI client 后尽快结束数据库事务，不要在外网调用期间
        # 持有 PostgreSQL idle in transaction 的连接。
        db.rollback()
        info = await client.get_account_info()
        tenancy_name = await client.get_tenancy_name()

        account = db.get(Account, account_id)
        if account is None:
            return
        # 用户手动指定的账户类型不允许由异步结果覆盖。
        if info.get("account_type") and not account.account_type_manual:
            account.account_type = info["account_type"]
        if info.get("registered_at"):
            account.registered_at = info["registered_at"]
        if tenancy_name:
            account.tenancy_name = tenancy_name
        account.status = "healthy"
        db.commit()
        logger.info("账号 %s 自动识别完成", account_id)
    except Exception as e:
        db.rollback()
        logger.warning("账号 %s 自动识别失败：%s", account_id, str(e)[:120])
    finally:
        if client is not None:
            try:
                await client.aclose()
            except Exception:
                logger.warning("账号 %s OCI 客户端关闭失败", account_id)
        db.close()


@celery.task(name="accounts.detect_imported", ignore_result=True)
def detect_imported_account(account_id: int) -> None:
    """后台识别账户资料，失败不影响已经保存的 OCI 账户。"""
    asyncio.run(_detect(account_id))
