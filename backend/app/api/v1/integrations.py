import hashlib
import hmac
import secrets
from decimal import Decimal, InvalidOperation
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.config.settings import settings
from app.core.database import get_db
from app.models import (User, IntegrationAPIKey, ChannelAccount, ExternalCustomerIdentity,
                        Conversation, Message, EshopCustomer, EshopProduct, utcnow)
from app.core.security import role_required
from app.services.accounts import PLATFORMS, require_account
from app.services.orchestrator import answer

router = APIRouter(tags=["integrations"])


class APIKeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)

    @field_validator("name")
    @classmethod
    def nonempty_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("name cannot be blank")
        return value


class GoofishMessageInput(BaseModel):
    platform_code: str = Field(min_length=1, max_length=32)
    external_account_id: str = Field(min_length=1, max_length=128)
    peer_user_id: str = Field(min_length=1, max_length=128)
    cid: str = Field(min_length=1, max_length=128)
    message_id: str = Field(min_length=1, max_length=128)
    content: str = Field(min_length=1, max_length=4000)
    customer_name: str = Field(default="", max_length=128)
    avatar_url: str = Field(default="", max_length=1024)


def _key_view(row: IntegrationAPIKey) -> dict:
    return {"id": row.id, "name": row.name,
            "masked_key": f"{row.key_prefix}••••••{row.key_suffix}",
            "created_at": row.created_at.isoformat(),
            "last_used_at": row.last_used_at.isoformat() if row.last_used_at else None}


@router.get("/api/admin/api-keys")
def list_api_keys(user: User = Depends(role_required("ADMIN")), db: Session = Depends(get_db)):
    rows = db.scalars(select(IntegrationAPIKey).where(
        IntegrationAPIKey.owner_user_id == user.id, IntegrationAPIKey.revoked_at.is_(None)
    ).order_by(IntegrationAPIKey.id.desc())).all()
    return [_key_view(row) for row in rows]


@router.post("/api/admin/api-keys")
def create_api_key(body: APIKeyCreate, user: User = Depends(role_required("ADMIN")), db: Session = Depends(get_db)):
    raw_key = "gfs_" + secrets.token_urlsafe(36)
    digest = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
    row = IntegrationAPIKey(owner_user_id=user.id, name=body.name.strip(),
                            key_prefix=raw_key[:10], key_suffix=raw_key[-4:], key_hash=digest)
    db.add(row)
    db.commit()
    db.refresh(row)
    return {**_key_view(row), "key": raw_key}


@router.delete("/api/admin/api-keys/{key_id}")
def revoke_api_key(key_id: int, user: User = Depends(role_required("ADMIN")), db: Session = Depends(get_db)):
    row = db.scalar(select(IntegrationAPIKey).where(
        IntegrationAPIKey.id == key_id, IntegrationAPIKey.owner_user_id == user.id,
        IntegrationAPIKey.revoked_at.is_(None)))
    if not row:
        raise HTTPException(404, "API Key not found")
    row.revoked_at = utcnow()
    db.commit()
    return {"ok": True}


def _api_key_owner(raw_key: str, db: Session) -> tuple[IntegrationAPIKey, User]:
    if not raw_key or len(raw_key) > 256:
        raise HTTPException(401, "Invalid API Key")
    digest = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
    row = db.scalar(select(IntegrationAPIKey).where(
        IntegrationAPIKey.key_hash == digest, IntegrationAPIKey.revoked_at.is_(None)))
    if not row or not hmac.compare_digest(row.key_hash, digest):
        raise HTTPException(401, "Invalid API Key")
    owner = db.get(User, row.owner_user_id)
    if (not owner or not owner.active or owner.kind != "STAFF" or owner.user_type != "B"
            or owner.role not in ("ADMIN", "SUPER_ADMIN")):
        raise HTTPException(403, "API Key owner is unavailable")
    row.last_used_at = utcnow()
    return row, owner


@router.get("/api/integration/accounts")
def integration_accounts(x_api_key: str = Header(default="", alias="X-API-Key"),
                         db: Session = Depends(get_db)):
    _, owner = _api_key_owner(x_api_key, db)
    rows = db.scalars(select(ChannelAccount).where(ChannelAccount.active.is_(True)).order_by(ChannelAccount.id)).all()
    visible = []
    for row in rows:
        try:
            require_account(db, row.id, owner)
        except HTTPException:
            continue
        visible.append({"id": row.id, "platform_code": row.platform_code,
                        "name": row.name, "external_account_id": row.external_account_id})
    db.commit()
    return {"items": visible}


@router.post("/api/integration/goofish/messages")
def receive_goofish_message(body: GoofishMessageInput,
                            x_api_key: str = Header(default="", alias="X-API-Key"),
                            db: Session = Depends(get_db)):
    _, owner = _api_key_owner(x_api_key, db)
    platform_code = body.platform_code.strip().upper()
    external_account_id = body.external_account_id.strip()
    peer_user_id = body.peer_user_id.strip()
    cid = body.cid.strip()
    message_id = body.message_id.strip()
    content = body.content.strip()
    customer_name = body.customer_name.strip()[:128] or peer_user_id
    avatar_url = body.avatar_url.strip()
    if not avatar_url.startswith(("https://", "http://")):
        avatar_url = ""
    if not (platform_code and external_account_id and peer_user_id and cid and message_id and content):
        raise HTTPException(422, "Message fields cannot be blank")
    if platform_code not in PLATFORMS:
        raise HTTPException(422, "Unsupported platform")
    accounts = db.scalars(select(ChannelAccount).where(
        ChannelAccount.platform_code == platform_code,
        ChannelAccount.external_account_id == external_account_id,
        ChannelAccount.active.is_(True)).limit(2)).all()
    if not accounts:
        raise HTTPException(404, "No active channel account matches platform_code and external_account_id")
    if len(accounts) > 1:
        raise HTTPException(409, "Duplicate channel accounts match this platform seller ID")
    account = accounts[0]
    try:
        require_account(db, account.id, owner)
    except HTTPException as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc

    identity = db.scalar(select(ExternalCustomerIdentity).where(
        ExternalCustomerIdentity.account_id == account.id,
        ExternalCustomerIdentity.external_user_id == peer_user_id))
    if identity:
        customer = db.get(User, identity.user_id)
        if not customer or not customer.active or customer.tenant_id != owner.tenant_id:
            raise HTTPException(409, "Mapped customer identity is unavailable")
    else:
        external_hash = hashlib.sha256(f"{account.id}:{peer_user_id}".encode("utf-8")).hexdigest()[:36]
        username = f"xianyu-{account.id}-{external_hash}"
        customer = db.scalar(select(User).where(User.username == username))
        if not customer:
            customer = User(tenant_id=owner.tenant_id, kind="CUSTOMER", user_type="C", role="CUSTOMER",
                            username=username, display_name=customer_name, avatar_url=avatar_url or None)
            db.add(customer)
            db.flush()
        if customer.kind != "CUSTOMER" or customer.user_type != "C":
            raise HTTPException(409, "Generated customer username is already used by a non-customer")
        identity = ExternalCustomerIdentity(account_id=account.id,
                                            external_user_id=peer_user_id, user_id=customer.id)
        db.add(identity)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            identity = db.scalar(select(ExternalCustomerIdentity).where(
                ExternalCustomerIdentity.account_id == account.id,
                ExternalCustomerIdentity.external_user_id == peer_user_id))
            if not identity:
                raise HTTPException(409, "Could not create external customer identity")
            customer = db.get(User, identity.user_id)

    if body.customer_name.strip():
        customer.display_name = customer_name
    if avatar_url:
        customer.avatar_url = avatar_url
    profile = db.scalar(select(EshopCustomer).where(
        EshopCustomer.account_id == account.id, EshopCustomer.user_id == customer.id))
    if profile:
        profile.name = customer_name
    else:
        db.add(EshopCustomer(tenant_id=owner.tenant_id, account_id=account.id,
                             user_id=customer.id, name=customer_name))

    duplicate = db.scalar(select(Message).join(Conversation, Conversation.id == Message.conversation_id).where(
        Conversation.tenant_id == owner.tenant_id,
        Conversation.account_id == account.id,
        Conversation.external_conversation_id == cid,
        Conversation.user_id == customer.id,
        Message.external_message_id == message_id,
        Message.sender_type == "CUSTOMER").order_by(Message.id.desc()))
    if duplicate:
        old_conversation = db.get(Conversation, duplicate.conversation_id)
        reply = db.scalar(select(Message).where(
            Message.conversation_id == old_conversation.id, Message.sender_type == "AI",
            Message.id > duplicate.id).order_by(Message.id).limit(1))
        db.commit()
        return {"success": True, "data": {"account_id": account.id, "customer_id": customer.id,
                "conversation_id": old_conversation.id, "message_id": duplicate.id,
                "duplicate": True, "conversation_status": old_conversation.status,
                "reply": {"id": reply.id, "content": reply.content} if reply else None}}

    conversation = db.scalar(select(Conversation).where(
        Conversation.tenant_id == owner.tenant_id,
        Conversation.account_id == account.id,
        Conversation.external_conversation_id == cid).order_by(Conversation.id.desc()))
    if conversation and conversation.user_id != customer.id:
        raise HTTPException(409, "CID is already associated with a different external customer")
    if conversation and conversation.status == "CLOSED":
        conversation = None
    if not conversation:
        conversation = Conversation(tenant_id=owner.tenant_id, user_id=customer.id,
                                    account_id=account.id, external_conversation_id=cid)
        db.add(conversation)
        db.flush()

    incoming = Message(conversation_id=conversation.id, sender_type="CUSTOMER", content=content,
                       external_message_id=message_id)
    conversation.last_message_at = datetime.now(timezone.utc)
    db.add(incoming)
    db.commit()
    db.refresh(incoming)
    reply = answer(db, conversation, customer, content) if conversation.status == "AI_ACTIVE" else None
    db.commit()
    return {"success": True, "data": {"account_id": account.id, "customer_id": customer.id,
            "conversation_id": conversation.id, "message_id": incoming.id, "duplicate": False,
            "conversation_status": conversation.status, "handoff_reason": conversation.handoff_reason,
            "reply": {"id": reply.id, "content": reply.content} if reply else None}}


class GoofishAccountSyncInput(BaseModel):
    platform_code: str = Field(default='XIANYU', min_length=1, max_length=32)
    external_account_id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=128)


class GoofishProductSnapshotInput(BaseModel):
    platform_code: str = Field(default='XIANYU', min_length=1, max_length=32)
    external_account_id: str = Field(min_length=1, max_length=128)
    products: list[dict] = Field(max_length=2000)
    complete: bool = False


@router.post('/api/integration/goofish/accounts')
def sync_goofish_account(body: GoofishAccountSyncInput,
                         x_api_key: str = Header(default='', alias='X-API-Key'),
                         db: Session = Depends(get_db)):
    _, owner = _api_key_owner(x_api_key, db)
    platform = body.platform_code.strip().upper()
    seller_id, name = body.external_account_id.strip(), body.name.strip()
    if platform != 'XIANYU' or not seller_id or not name:
        raise HTTPException(422, '闲鱼平台、卖家账号 ID 和名称不能为空')
    rows = db.scalars(select(ChannelAccount).where(ChannelAccount.platform_code == platform,
        ChannelAccount.external_account_id == seller_id)).all()
    if len(rows) > 1:
        raise HTTPException(409, '卖家账号 ID 重复，无法确定接入账号')
    if rows:
        account = rows[0]
        account.name = name
        account.active = True
    else:
        account = ChannelAccount(platform_code=platform, name=name, external_account_id=seller_id,
                                 category='ECOMMERCE', commerce_enabled=True, active=True)
        db.add(account)
        try:
            db.flush()
        except IntegrityError as exc:
            db.rollback()
            raise HTTPException(409, '闲鱼接入账号名称已存在，请先在客服系统处理重名账号') from exc
    db.commit()
    db.refresh(account)
    return {'success': True, 'data': {'id': account.id, 'platform_code': account.platform_code,
            'name': account.name, 'external_account_id': account.external_account_id}}


@router.post('/api/integration/goofish/products/snapshot')
def sync_goofish_products(body: GoofishProductSnapshotInput,
                          x_api_key: str = Header(default='', alias='X-API-Key'),
                          db: Session = Depends(get_db)):
    _, owner = _api_key_owner(x_api_key, db)
    platform = body.platform_code.strip().upper()
    seller_id = body.external_account_id.strip()
    if platform != 'XIANYU' or not seller_id:
        raise HTTPException(422, '闲鱼平台和卖家账号 ID 不能为空')
    if not body.complete:
        raise HTTPException(422, '商品快照不完整，拒绝更新商品下架状态')
    accounts = db.scalars(select(ChannelAccount).where(ChannelAccount.platform_code == platform,
        ChannelAccount.external_account_id == seller_id, ChannelAccount.active.is_(True))).all()
    if len(accounts) != 1:
        raise HTTPException(404, '未找到唯一的闲鱼接入账号，请先同步店铺')
    account = accounts[0]
    try:
        require_account(db, account.id, owner, commerce=True)
    except HTTPException as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    incoming = {}
    for raw in body.products:
        sku = str(raw.get('sku') or '').strip()
        name = str(raw.get('name') or '').strip()[:255]
        if not sku or len(sku) > 128 or not name:
            raise HTTPException(422, '商品必须包含有效 itemId 和标题')
        try:
            price = Decimal(str(raw.get('price') or '').replace('¥', '').replace(',', '').strip())
        except InvalidOperation as exc:
            raise HTTPException(422, f'商品 {sku} 价格格式无效') from exc
        if price <= 0:
            raise HTTPException(422, f'商品 {sku} 价格必须大于 0')
        incoming[sku] = (name, price.quantize(Decimal('0.01')))
    existing = db.scalars(select(EshopProduct).where(EshopProduct.account_id == account.id)).all()
    existing_by_sku = {row.sku: row for row in existing}
    for sku, (name, price) in incoming.items():
        row = existing_by_sku.get(sku)
        if row:
            row.name, row.price, row.status = name, price, 'ON_SALE'
            # Keep inventory and reserved values: stock is maintained manually.
        else:
            db.add(EshopProduct(tenant_id=owner.tenant_id, account_id=account.id, sku=sku,
                                name=name, price=price, inventory=1, reserved=0,
                                status='ON_SALE', description=''))
    off_sale = 0
    for row in existing:
        if row.sku not in incoming and row.status != 'OFF_SALE':
            row.status = 'OFF_SALE'
            off_sale += 1
    db.commit()
    return {'success': True, 'data': {'account_id': account.id, 'received': len(incoming),
            'created': sum(1 for sku in incoming if sku not in existing_by_sku),
            'updated': sum(1 for sku in incoming if sku in existing_by_sku), 'marked_off_sale': off_sale}}

@router.get('/api/admin/integrations')
def integrations_info(user: User = Depends(role_required('ADMIN', 'KNOWLEDGE_MANAGER', 'VIEWER'))):
    s = settings()
    return {'llm': {'mode': s.llm_mode, 'model': s.llm_model, 'configured': bool(s.llm_api_key)},
            'embedding': {'model': s.embedding_model, 'dimensions': s.embedding_dim, 'configured': bool(s.embedding_api_key)},
            'rerank': {'model': s.rerank_model, 'configured': bool(s.rerank_api_key)},
            'business': {'mode': s.business_mode, 'demo_enabled': s.demo_enabled},
            'search': {'configured': bool(s.opensearch_url)}, 'storage': 'MinIO' if s.minio_endpoint else '本地文件'}
