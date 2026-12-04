"""Import all models so migrations see the complete metadata."""
from .base import Base, utcnow
from .user import Tenant, User
from .channel import ChannelAccount, StaffAccountAccess, ExternalCustomerIdentity
from .conversation import Conversation, Message, PendingAction, Feedback
from .knowledge import Document, DocumentVersion, Chunk
from .trace import QuestionTrace, QuestionTraceNode, QuestionTracePayload
from .system import AuditLog, ConfigVersion, PromptTemplate
from .api_key import IntegrationAPIKey
from .eshop import EshopCustomer, EshopProduct, EshopOrder, EshopOrderItem, EshopPayment, EshopShipment, EshopRefund, EshopInventoryLog, EshopOperation
