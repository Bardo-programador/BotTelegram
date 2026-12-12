# Documentação Inicial — Bot de Promoções no Telegram

## 1. Ambiente de Desenvolvimento e Specs

O ambiente de desenvolvimento foi pensado para estudos e testes do **OpenBot** em dois cenários complementares, separando o uso de modelos locais (na GPU) do uso de modelos de assinatura.

### Máquinas e Especificações

* **PC Desktop (Foco em Modelos Locais e GPU)**
  * **CPU:** AMD Ryzen 3 5300G
  * **Memória RAM:** 16 GB
  * **GPU:** AMD Radeon RX 6600 (8 GB de VRAM)
  * **Papel no projeto:** Hospedar modelos locais quantizados em 4 bits (`Q4_K_M`, na faixa de 7B–9B parâmetros, até ~6 GB de peso para manter margem de VRAM e contexto), executar a extração de informações e testar prompts/schemas localmente.
  * **Observação de configuração:** Ajustar o backend gráfico da GPU (como Vulkan no Ollama/LM Studio ou `HSA_OVERRIDE_GFX_VERSION=10.3.0` no Linux para ROCm) e ampliar o tamanho de contexto (ex.: 16K tokens) quando necessário para o agente.
* **Laptop (Foco em Mobilidade e Modelos de Assinatura)**
  * **Especificações:** Sem GPU dedicada robusta (conforme o planejamento inicial).
  * **Papel no projeto:** Desenvolver e testar usando modelos de assinatura conectados ao OpenBot, podendo também apontar para o serviço de modelo local rodando no Desktop pela rede local quando desejado.

### Divisão de Papéis Durante o Desenvolvimento

* **Modelos de Assinatura:** Arquitetura inicial, estruturação de módulos, integração assíncrona, resolução de problemas complexos e escrita da base de código/testes.
* **Modelos Locais:** Geração de mensagens sintéticas (*mocks*) para teste, ajuste e validação de prompts/JSON com a mesma faixa de modelo usada no fluxo, utilitários pequenos, análise local de logs com dados sensíveis e *autocomplete* no editor.
* **Validação e Testes:** Os testes são executados pelo desenvolvedor (com *mocks*, testes unitários e validação manual das saídas), não pelo provedor do modelo.

---

## 2. Requisitos da Aplicação

O sistema tem como objetivo monitorar grupos de promoções no Telegram, estruturar ofertas em um banco local e permitir consultas e alertas de preço via chat privado.

### Requisitos Funcionais

* **Ingestão de Mensagens via UserBot:**
  * Escutar eventos de novas mensagens em grupos de promoções configurados usando uma conta de usuário (ex.: Telethon ou Pyrogram).
  * Encaminhar as mensagens capturadas de forma assíncrona (via fila interna, como `asyncio.Queue`) para não bloquear a escuta do Telegram.
* **Limpeza e Extração Estruturada:**
  * Filtrar mensagens irrelevantes ou sem conteúdo útil antes da extração (ex.: ruído/stickers/mensagens sem dados de oferta).
  * Extrair informações estruturadas (em formato JSON validado) das mensagens, como produto, preços (à vista/parcelado), cupom, loja e link.
* **Persistência em Banco de Dados Local:**
  * Salvar as ofertas extraídas e o estado/histórico relevante em um banco local (ex.: SQLite), permitindo buscas rápidas sem depender do histórico bruto dos grupos.
* **Consultas via Bot Oficial do Telegram:**
  * Receber perguntas do usuário no chat privado por meio de um bot oficial (criado via `@BotFather`).
  * Responder consultas diretas (ex.: *"Tem algum produto X em promoção?"* ou *"Tem cupom Y?"*) convertendo a intenção em filtros de busca no banco local e formatando a resposta.
* **Alertas de Preço:**
  * Permitir cadastrar, listar e remover alertas de preço (ex.: *"Me avise quando um produto A chegar a B reais"*).
  * Avaliar preços de novas ofertas persistidas em relação aos alertas ativos e disparar notificações pelo bot oficial quando a condição for atingida.

### Requisitos Não Funcionais e Operacionais

* **Assincronia e Desacoplamento:** Separar a escuta de mensagens, o processamento/extração, a persistência no banco e o atendimento/alertas do bot para evitar gargalos e bloqueios.
* **Rastreabilidade e Observabilidade:** Registrar logs estruturados com `trace_id` (ex.: combinando `chat_id` e `message_id`), `timestamp`, `level`, `component` e `latency_ms`, evitando gravar segredos (`BOT_TOKEN`, `API_ID`, `API_HASH`, sessões) ou dados sensíveis desnecessários.
* **Confiabilidade e Resiliência:** Validar saídas estruturadas do modelo antes de gravar no banco, lidar com falhas de formatação/exceções sem derrubar o pipeline e respeitar limites de requisição do Telegram (`FloodWaitError`).
* **Controle de Custo e Recursos:** Priorizar modelos locais para tarefas repetitivas e em volume, mantendo lógica determinística (regras de comparação numérica, deduplicação e envio de mensagens) no código.
