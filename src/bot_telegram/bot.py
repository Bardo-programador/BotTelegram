"""Official Telegram bot user interaction contracts and command routing."""

import re
from decimal import Decimal, InvalidOperation
from typing import Protocol

from bot_telegram.embeddings import EmbeddingClientProtocol
from bot_telegram.models import OfferSearchQuery, PriceAlert
from bot_telegram.repository import AlertRepository, OfferRepository

_HELP_TEXT = (
    "🤖 Bot de Promoções — Comandos disponíveis:\n"
    "• Envie qualquer pergunta para buscar ofertas (ex.: 'Tem monitor 144hz até 900?')\n"
    "• /alerta <produto> [preço] — Cria alerta com preço máximo ou para qualquer promoção "
    "(ex.: /alerta nitro v15 4200 ou /alerta fone bluetooth)\n"
    "• /alertas — Lista seus alertas ativos\n"
    "• /remover <id> — Remove um alerta pelo ID (ex.: /remover 1)\n"
    "• /id — Mostra seu user_id do Telegram\n"
    "• /ajuda — Mostra esta mensagem"
)

_ALERTS_USAGE = (
    "Uso correto: /alerta <produto> [preço]\n"
    "Exemplos:\n"
    "• /alerta nitro v15 4200 (avisa até R$ 4.200,00)\n"
    "• /alerta fone bluetooth (avisa qualquer promoção)"
)

_NUMERIC_LIKE_RE = re.compile(r"^(?:r\$)?\s*-?\d[\d.,]*$", re.IGNORECASE)


def _parse_brl_decimal(raw_price: str) -> Decimal | None:
    """Parse BRL or plain price strings such as '4.299,90', '4299,90', or '4299.90'."""
    cleaned = raw_price.strip().removeprefix("R$").removeprefix("r$").strip()
    if not cleaned:
        return None
    if "," in cleaned and "." in cleaned:
        normalized = cleaned.replace(".", "").replace(",", ".")
    elif "," in cleaned:
        normalized = cleaned.replace(",", ".")
    else:
        normalized = cleaned

    try:
        value = Decimal(normalized)
    except InvalidOperation:
        return None
    return value if value > 0 else None


def _parse_alerta_command(parts: list[str]) -> tuple[str, Decimal | None] | None:
    """Parse '/alerta <produto> [preço]', allowing optional target price."""
    if len(parts) < 2:
        return None

    raw_args = " ".join(parts[1:]).strip()
    if len(raw_args) >= 2 and (
        (raw_args.startswith('"') and raw_args.endswith('"'))
        or (raw_args.startswith("'") and raw_args.endswith("'"))
    ):
        quoted_product = raw_args[1:-1].strip()
        return (quoted_product, None) if quoted_product else None

    last_token = parts[-1]
    if last_token.lower() == "r$":
        return None

    if len(parts) >= 3 and _NUMERIC_LIKE_RE.fullmatch(last_token):
        target_price = _parse_brl_decimal(last_token)
        if target_price is None:
            return None
        if parts[-2].lower() == "r$":
            product_tokens = parts[1:-2]
        else:
            product_tokens = parts[1:-1]
        product_keyword = " ".join(product_tokens).strip()
        if not product_keyword:
            return None
        return product_keyword, target_price

    if len(parts) == 2 and _NUMERIC_LIKE_RE.fullmatch(last_token):
        return None

    product_keyword = " ".join(parts[1:]).strip()
    return (product_keyword, None) if product_keyword else None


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
        embedder: EmbeddingClientProtocol | None = None,
        min_similarity: float = 0.56,
    ) -> None:
        self.offer_repo = offer_repo
        self.alert_repo = alert_repo
        self.intent_parser = intent_parser
        self.embedder = embedder
        self.min_similarity = min_similarity

    async def handle_incoming_text(self, user_id: int, text: str) -> str:
        """Route slash commands deterministically or delegate free text to offer search."""
        stripped = text.strip()
        if not stripped:
            return _HELP_TEXT

        if not stripped.startswith("/"):
            return await self.handle_search_message(user_id=user_id, text=stripped)

        parts = stripped.split()
        command = parts[0].split("@", 1)[0].lower()

        if command in {"/start", "/ajuda", "/help"}:
            return _HELP_TEXT

        if command == "/id":
            return f"Seu user_id no Telegram é: {user_id}"

        if command == "/alertas":
            return self.handle_list_alerts(user_id=user_id)

        if command == "/alerta":
            parsed = _parse_alerta_command(parts)
            if parsed is None:
                return _ALERTS_USAGE
            product_keyword, target_price = parsed
            alert_embedding: list[float] | None = None
            if self.embedder is not None:
                try:
                    vec = await self.embedder.embed_text(product_keyword)
                    if vec:
                        alert_embedding = vec
                except Exception:
                    alert_embedding = None
            return self.handle_create_alert(
                user_id=user_id,
                product_keyword=product_keyword,
                target_price=target_price,
                embedding=alert_embedding,
            )

        if command == "/remover":
            if len(parts) != 2:
                return "Uso correto: /remover <id> (ex.: /remover 1)"
            raw_id = parts[1].lstrip("#")
            if not raw_id.isdigit():
                return "ID inválido. Use /alertas para ver o número do alerta e /remover <id>."
            return self.handle_remove_alert(user_id=user_id, alert_id=int(raw_id))

        return f"Comando desconhecido: {command}\n\n{_HELP_TEXT}"

    async def handle_search_message(self, user_id: int, text: str) -> str:
        """Convert user text into filters, search offers (hybrid semantic + SQL), and format reply."""
        query = await self.intent_parser.parse_query(text)
        if not any(
            [
                query.product_keyword,
                query.coupon_keyword,
                query.store,
                query.max_price is not None,
                query.only_with_coupon,
            ]
        ):
            return (
                "Não consegui identificar o produto ou filtro na sua busca. "
                "Tente algo como: 'ventoinha para pc' ou 'monitor até 900'."
            )

        query_embedding: list[float] | None = None
        if self.embedder is not None and query.product_keyword:
            try:
                vec = await self.embedder.embed_text(query.product_keyword)
                if vec:
                    query_embedding = vec
            except Exception:
                query_embedding = None

        if query_embedding is not None:
            results = self.offer_repo.search_offers(
                query,
                query_embedding=query_embedding,
                min_similarity=self.min_similarity,
            )
        else:
            results = self.offer_repo.search_offers(query)

        if not results:
            return "Nenhum resultado encontrado para sua busca."
        lines = ["Encontrei as seguintes ofertas:"]
        for offer in results[:10]:
            lines.append(f"Produto: {offer.product}")
            lines.append(f"Preço: R$ {offer.price_cash}")
            if offer.price_installment is not None:
                lines.append(
                    f"Parcelado: R$ {offer.price_installment} em {offer.installments_count}x"
                )
            if offer.coupon:
                lines.append(f"Cupom: {offer.coupon}")
            if offer.store:
                lines.append(f"Loja: {offer.store}")
            lines.append(f"Link: {offer.url}")
            lines.append("")
        return "\n".join(lines).strip()

    def handle_create_alert(
        self,
        user_id: int,
        product_keyword: str,
        target_price: Decimal | None = None,
        embedding: list[float] | None = None,
    ) -> str:
        """Create a price alert for the user and return confirmation text."""
        new_alert = PriceAlert(
            user_id=user_id,
            product_keyword=product_keyword,
            target_price=target_price,
        )
        if embedding is not None:
            alert = self.alert_repo.create_alert(new_alert, embedding=embedding)
        else:
            alert = self.alert_repo.create_alert(new_alert)
        if target_price is None:
            return (
                f"Alerta #{alert.id} criado! Você será notificado sobre "
                f"qualquer promoção de {product_keyword}."
            )
        return (
            f"Alerta #{alert.id} criado! Você será notificado quando o preço de "
            f"{product_keyword} cair para R$ {target_price}."
        )

    def handle_list_alerts(self, user_id: int) -> str:
        """List active price alerts for the user."""
        alerts = self.alert_repo.list_user_alerts(user_id)
        if not alerts:
            return "Você não tem alertas ativos."
        lines = ["Seus alertas ativos:"]
        for alert in alerts:
            if alert.target_price is None:
                lines.append(f"- #{alert.id}: {alert.product_keyword} (qualquer preço)")
            else:
                lines.append(
                    f"- #{alert.id}: {alert.product_keyword} (alvo: R$ {alert.target_price})"
                )
        return "\n".join(lines)

    def handle_remove_alert(self, user_id: int, alert_id: int) -> str:
        """Remove a user's alert and return confirmation or not-found text."""
        removed = self.alert_repo.remove_alert(user_id, alert_id)
        if removed:
            return "Alerta removido com sucesso."
        return "Alerta não encontrado."
