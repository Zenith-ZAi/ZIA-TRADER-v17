# ZIA-TRADER-v17 — Diagramas de Engenharia (B19.4)

Estes 12 diagramas refletem o código efetivamente implementado no repositório (`engineering/b19-4-core-integrity`), distinguindo explicitamente componentes **[IMPLEMENTED]**, **[SIMULATED]** e **[PENDING VPS/EXTERNAL]**.

## 1. Arquitetura Completa do Sistema

```mermaid
flowchart TB
    subgraph Client["Frontend (React 19 + Vite 8) [IMPLEMENTED]"]
        UI["Painel /app/ (Dashboard, Mercado, Ledger, Credenciais, MFA/Passkeys, Emergência)"]
    end
    subgraph Edge["Nginx TLS Reverse Proxy [IMPLEMENTED / PENDING VPS TLS]"]
        NGX["deploy/nginx.conf + frontend-nginx.conf"]
    end
    subgraph API["FastAPI Backend [IMPLEMENTED]"]
        AUTH["Auth / Identity / Passkeys"]
        OPS["Operations / Ledger Status / Gates"]
        MKT["Market / Candles / AI Decisions"]
        VAULT_API["Exchange Credentials API"]
    end
    subgraph Core["Core, AI, Risk & Execution [IMPLEMENTED]"]
        AI["AI Voting (0.30/0.30/0.40) + Preflight"]
        RISK["RiskAI + Circuit Breaker + Gates G1-G12"]
        OM["OrderManager + Virtual Broker [SIMULATED]"]
        LEDGER["AuthoritativeLedgerService (append-only)"]
        GW["ExchangeGateway + BinanceSpotTestnetReadOnlyAdapter"]
    end
    subgraph Infra["Persistência & Externos"]
        PG["PostgreSQL 16 (Alembic d8a11c4e52f0) [IMPLEMENTED]"]
        RD["Redis 7 (Rate Limit / Locks) [IMPLEMENTED]"]
        KMS["AWS KMS [PENDING VPS IAM]"]
        BIN["Binance Spot Testnet [EXTERNALLY VALIDATED READ-ONLY]"]
    end
    UI --> NGX --> API
    AUTH --> PG
    OPS --> OM & LEDGER & RISK
    MKT --> AI
    VAULT_API --> KMS & PG
    OM --> RISK --> LEDGER
    GW --> KMS & BIN
    API --> RD
```

## 2. Fluxo de Autenticação e Autorização

```mermaid
sequenceDiagram
    participant U as Usuário (React)
    participant A as FastAPI (auth/identity/passkeys)
    participant B as core/auth_scope_bridge.py
    participant S as core/client_scope.py
    participant DB as PostgreSQL (RLS)
    U->>A: POST /token ou /auth/login (+ MFA / Passkey)
    A->>DB: Valida credenciais / sessão / papel
    DB-->>A: AuthenticatedUser (JWT HS256)
    A-->>U: access_token (sessionStorage, nunca localStorage)
    U->>A: Request autenticado (Bearer token)
    A->>B: caller_from_verified_identity(identity)
    B->>S: resolve_client_scope(tenant_id, account_id, required_role)
    S->>DB: Query tenant + membership + broker_account (fail-closed)
    DB-->>S: ClientScope ou ScopeResolutionError
```

## 3. Ciclo de Vida de Credenciais

```mermaid
stateDiagram-v2
    [*] --> Created: store() [AES-256-GCM + KMS Data Key]
    Created --> Active: version=1, audit(created)
    Active --> Leased: retrieve() [short-lived CredentialMaterial]
    Leased --> Active: material.close() [bytearray zero-wipe]
    Active --> Rotated: store(expected_version=N) -> version=N+1
    Rotated --> Active: audit(rotated)
    Active --> Revoked: revoke(expected_version=N) [ciphertext wiped]
    Revoked --> [*]
```

## 4. Fluxo do Exchange Gateway (Read-Only)

```mermaid
flowchart LR
    CALLER["TrustedCaller [IMPLEMENTED]"] --> GW["ExchangeGateway._read() [IMPLEMENTED]"]
    GW -->|"flag=false"| BLOCK1["ExchangeGatewayDisabledError"]
    GW -->|"resolve_client_scope"| SCOPE["Tenant + Account + Role=trader"]
    SCOPE -->|"retrieve + commit audit"| LEASE["CredentialMaterial (short-lived)"]
    LEASE -->|"allowlist: binance+testnet"| ADAPTER["BinanceSpotTestnetReadOnlyAdapter"]
    ADAPTER -->|"GET /account, /openOrders, /myTrades"| TESTNET["testnet.binance.vision [EXTERNALLY VALIDATED]"]
    ADAPTER -->|"finally"| WIPE["adapter.close() + material.close()"]
```

## 5. Fluxo de Inferência e Votação de IA

```mermaid
flowchart TD
    DATA["Candles UTC + Features Causais [IMPLEMENTED]"] --> PRE["ai/preflight.py [IMPLEMENTED]"]
    PRE -->|"artefato ausente/inválido"| HOLD0["HOLD (preflight rejection)"]
    PRE --> T["Transformer (0.30)"]
    PRE --> L["LSTM (0.30)"]
    PRE --> E["Ensemble RF+XGB (0.40)"]
    T & L & E --> VOTE["core/model_voting.py [IMPLEMENTED]"]
    VOTE -->|"NaN/Inf/baixa confiança/conflito/cobertura < 0.40"| HOLD1["HOLD (fail-closed)"]
    VOTE -->|"consenso válido"| SIG["Sinal direcional → Gates G1-G12"]
    VPS["Treino Pesado & Qualificação OOS [PENDING VPS]"] -.-> PRE
```

## 6. Pipeline de Dados de Mercado

```mermaid
flowchart LR
    PUB["Binance Public API (data-api.binance.vision) [IMPLEMENTED]"] --> COL["core/market_data_collector.py"]
    CERT["Datasets Certificados B1 (.csv.gz + SHA-256) [IMPLEMENTED]"] --> CAT["core/historical_catalog.py"]
    COL & CAT --> FQ["core/feed_quality.py (UTC, gaps, staleness)"]
    FQ --> CA["core/candle_analysis.py (features causais)"]
    CA --> PG["PostgreSQL market_candles"]
    CA --> AI["Motor de Decisão / Replay"]
```

## 7. Ledger Financeiro e Reconciliação

```mermaid
flowchart TD
    SNAP1["Balance Snapshot Abertura (ledger_balance_snapshot_v1)"] --> REC["AuthoritativeLedgerService.reconcile_period() [IMPLEMENTED]"]
    FACTS["Fatos Append-Only (ledger_fact_v1: fill, fee, funding, cashflow)"] --> REC
    SNAP2["Balance Snapshot Fechamento"] --> REC
    REC -->|"assert_no_mixed_evidence_classes"| ISO["Separação: simulated | backtest | testnet | production"]
    REC --> CLOS["LedgerPeriodClosureV1 (append-only)"]
    REC --> GATE["evaluate_authoritative_ledger_gate() [IMPLEMENTED]"]
    GATE -->|"divergência / stale / ausente"| BLK["Bloqueia Nova Exposição (fail-closed)"]
    GATE -->|"reconciliado"| OK["Evidência consistente"]
```

## 8. Fluxo de Risco e Execução (Gates G1–G12)

```mermaid
flowchart LR
    REQ["Ordem Manual / Sinal IA"] --> OM["execution/order_manager.py [IMPLEMENTED]"]
    OM --> GATES["TradingGateEvaluator G1-G12 [IMPLEMENTED]"]
    GATES -->|"G1-G6: Startup/Feed/Sinal/Modelo/Voto"| CHECK1{Passou?}
    CHECK1 -->|"Não"| REJ["Rejeitado / HOLD"]
    CHECK1 -->|"Sim"| RISK["G7-G12: RiskAI, Saldo, Autorização, Posição, Kill Switch, Ledger"]
    RISK -->|"LIVE_TRADING_ENABLED=false / Kill=true"| PAPER["Virtual Broker [SIMULATED]"]
    RISK -->|"Falha / Inconsistência"| REJ
```

## 9. Comunicação Frontend / Backend

```mermaid
sequenceDiagram
    participant F as React (/app/) [IMPLEMENTED]
    participant N as Nginx Proxy [IMPLEMENTED]
    participant B as FastAPI [IMPLEMENTED]
    F->>N: POST /token (form-urlencoded)
    N->>B: Proxy /token
    B-->>F: JWT access_token (sessionStorage)
    F->>B: GET /users/me + GET /system/status (15s poll)
    F->>B: GET /ledger/status, /market, /decisions, /auth/sessions, /healthz
    F->>B: WS /ws/dashboard (101 Upgrade)
    F->>B: 1º frame {"type":"auth","schema_version":"b14_ws_auth_v1","access_token":"..."}
    B-->>F: {"type":"snapshot","status":{...}} (ping/keepalive 20s)
```

## 10. Infraestrutura e Topologia de Rede

```mermaid
flowchart TB
    EXT["Tráfego Externo HTTPS :443 [PENDING VPS]"] --> NGX["nginx (TLS 1.2/1.3, HSTS, CSP, /metrics=404)"]
    subgraph FrontendNet["Rede Frontend"]
        NGX --> FE["frontend (static /app/, read-only)"]
        NGX --> API["api (FastAPI, nonroot, read-only)"]
    end
    subgraph BackendNet["Rede Backend Isolada"]
        API --> DB["PostgreSQL 16 (scram-sha-256, volumes persistentes)"]
        API --> RD["Redis 7 (AOF, senha obrigatória)"]
        WRK["worker (nonroot, read-only, heartbeat)"] --> DB & RD
    end
```

## 11. Recuperação de Falhas

```mermaid
flowchart TD
    FAIL["Falha (Restart / Redis Down / Divergência Ledger / Rate Limit)"] --> R1{"Tipo"}
    R1 -->|"Redis indisponível"| D1["/readyz -> 503; worker bloqueia início; rate limit degraded"]
    R1 -->|"Restart do processo"| D2["AuthoritativeLedgerService.recover_scope_state() reconstrói snapshots + fatos ordenados"]
    R1 -->|"Divergência financeira"| D3["blocks_new_risk=true; status=attention; novas entradas bloqueadas"]
    R1 -->|"429/5xx na Testnet"| D4["BinanceSpotTestnetReadOnlyAdapter: Retry-After + backoff exponencial limitado; fail-closed"]
    R1 -->|"Rollback de release"| D5["APP_IMAGE/FRONTEND_IMAGE anterior + pg_restore (nunca down -v)"]
```

## 12. Roadmap de Prontidão para VPS

```mermaid
flowchart LR
    B194["B19.4 Sandbox Consolidated [IMPLEMENTED & LOGICALLY VALIDATED]"] --> VPS1["1. Provisionar VPS + TLS + Firewall [PENDING VPS]"]
    VPS1 --> VPS2["2. Configurar AUTH_MODE=database + AWS KMS/IAM + RLS [PENDING VPS]"]
    VPS2 --> VPS3["3. Rotacionar Credenciais Testnet/APIs [PENDING VPS]"]
    VPS3 --> VPS4["4. Treino Pesado de Modelos + Walk-Forward OOS [PENDING VPS]"]
    VPS4 --> VPS5["5. Soak Test >= 72h + Backup/Restore + Load Test [PENDING VPS]"]
    VPS5 --> GATE["Aceitação de Staging (Live permanece desligado até aprovação explícita)"]
```
