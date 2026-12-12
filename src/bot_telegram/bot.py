"""Official Telegram bot user interaction contracts."""

from decimal import Decimal
from typing import Protocol

from bot_telegram.models import OfferSearchQuery, PriceAlert
from bot_telegram.repository import AlertRepository, OfferRepository


class QueryIntentParserProtocol(Protocol):
    """Protocol for converting natural-language user questions into OfferSearchQuery filters."""

    async def parse_query(self, user_text: str) -> OfferSearchQuery:
        """Parse a user chat message into structured offer search filters."""
        ...


class PromoBotService:
    """Handles private-chat search queries and price-alert management commands."""

    def __init__(
        self,
        offer_repo: OfferRepository,
        alert_repo: AlertRepository,
        intent_parser: QueryIntentParserProtocol,
    ) -> None:
        self.offer_repo = offer_repo
        self.alert_repo = alert_repo
        self.intent_parser = intent_parser

    async def handle_search_message(self, user_id: int, text: str) -> str:
        """Convert user text into filters, search offers, and format the response."""
        query = await self.intent_parser.parse_query(text)
        results = self.offer_repo.search_offers(query)
        if not results:
            return "Nenhum resultado encontrado para sua busca."
        lines = ["Encontrei as seguintes ofertas:"]
        for offer in results:
            lines.append(f"Produto: {offer.product}")
            lines.append(f"Preço: R$ {offer.price_cash}")
            if offer.price_installment is not None:
                lines.append(f"Parcelado: R$ {offer.price_installment} em {offer.installments_count}x")
            if offer.coupon:
                lines.append(f"Cupom: {offer.coupon}")
            if offer.store:
                lines.append(f"Loja: {offer.store}")
            lines.append(f"Link: {offer.url}")
        return "\n".join(lines)

    def handle_create_alert(
        self,
        user_id: int,
        product_keyword: str,
        target_price: Decimal,
    ) -> str:
        """Create a price alert for the user and return confirmation text."""
        alert = self.alert_repo.create_alert(
            PriceAlert(
                user_id=user_id,
                product_keyword=product_keyword,
                target_price=target_price,
            )
        )
        return f"Alerta criado! Você será notificado quando o preço de {product_keyword} cair para R$ {target_price}."

    def handle_list_alerts(self, user_id: int) -> str:
        """List active price alerts for the user."""
        alerts = self.alert_repo.list_user_alerts(user_id)
        if not alerts:
            return "Você não tem alertas ativos."
        lines = ["Seus alertas ativos:"]
        for alert in alerts:
            lines.append(f"- {alert.product_keyword} (alvo: R$ {alert.target_price})")
        return "\n".join(lines)

    def handle_remove_alert(self, user_id: int, alert_id: int) -> str:
        """Remove a user's alert and return confirmation or not-found text."""
        removed = self.alert_repo.remove_alert(user_id, alert_id)
        if removed:
            return f"Alerta removido com sucesso."
        return "Alerta não encontrado."
