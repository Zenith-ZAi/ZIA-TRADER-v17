"""B17.1 read-only market-intelligence/core audit; never executes an order.

Produces a static inventory of implemented, connected, separate, disabled and
missing capabilities. It does not alter engine rules, model weights or Gates.
Run: python scripts/sandbox/b17_1_audit.py [--output PATH]
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "docs/evidence/b17_1/audit_matrix.json"


def source(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def audit() -> dict:
    all_production = "\n".join(source(path) for path in [
        "core/engine.py", "core/sniper_engine.py", "core/market_signals.py", "core/pullback_strategy.py",
        "core/regime_detector.py", "core/candle_analysis.py", "core/command_manager.py", "core/pre_market_gate.py",
        "core/news_gate.py", "core/data_feeds.py", "core/feature_pipeline.py", "ai/feature_pipeline.py",
        "ai/whale_detector.py", "ai/ensemble_model.py", "core/model_voting.py", "core/trend_alignment.py",
        "execution/order_manager.py", "execution/trading_gates.py", "risk/risk_ai.py",
    ])
    advanced_terms = ["double_top", "double_bottom", "head_and_shoulders", "head_shoulders",
                      "ascending_triangle", "descending_triangle", "falling_wedge", "rising_wedge", "cup_and_handle"]
    advanced_found = [term for term in advanced_terms if term in all_production]
    items = [
        {
            "area": "candlestick_patterns", "status": "implemented_integrated_readonly",
            "files": ["core/candle_analysis.py", "api/routers/market.py"],
            "evidence": ["doji", "hammer_requires_reversal_context", "shooting_star_requires_reversal_context",
                         "bullish_engulfing", "bearish_engulfing", "breakout_upper_wick_unconfirmed"],
            "connection": "analyze_candles → /market/candles/analysis; not called by core/engine",
            "limitations": ["Padrões têm directional=false e requires_confirmation=true; não autorizam ordens.",
                            "B15 anatomy não é inserido na assinatura PatternMemory do engine.",
                            "O dicionário B15 não traz confidence_label; frontend B16 rotula força de contexto. Variável evidence é calculada e não devolvida."],
        },
        {
            "area": "advanced_chart_patterns", "status": "absent" if not advanced_found else "implemented",
            "files": [], "evidence": advanced_found,
            "connection": "Não há detector de padrão geométrico nomeado no código pesquisado.",
            "limitations": ["Não declarar suporte a double top, ombros-cabeça-ombros, triângulo ou cunha."],
        },
        {
            "area": "support_resistance", "status": "implemented_complementary",
            "files": ["core/candle_analysis.py", "core/pullback_strategy.py"],
            "evidence": ["support_20", "resistance_20", "_last_confirmed_pivots", "_line_at", "trendline"],
            "connection": "B15 extrema de20 barras na rota histórica; pullback integra pivôs confirmados e linha dinâmica no engine.",
            "limitations": ["As duas definições não são idênticas; B17.2 deve rotulá-las sem substituir silenciosamente."],
        },
        {
            "area": "trend", "status": "implemented_integrated",
            "files": ["core/market_signals.py", "core/trend_alignment.py", "core/engine.py"],
            "evidence": ["trend_component", "TrendAlignmentFilter.evaluate", "regime_info"],
            "connection": "engine503,666–674 → sinal técnico e veto de alinhamento; passar o gate não autoriza ordem.",
            "limitations": ["Sinal market_signals.regime usa labels de direção; regime detector usa labels de volatilidade/tendência."],
        },
        {
            "area": "volume", "status": "implemented_integrated",
            "files": ["core/market_signals.py", "risk/risk_ai.py", "core/candle_analysis.py"],
            "evidence": ["volume_component", "analyze_volume_flow", "volume_ratio"],
            "connection": "Sinal core e risco de volume; padrões históricos B15 exigem volume válido.",
            "limitations": ["Core usa média20, B15 mediana20 e RiskAI zscore20 exclui a barra atual da baseline."],
        },
        {
            "area": "volatility", "status": "implemented_integrated",
            "files": ["core/market_signals.py", "core/regime_detector.py", "core/pre_market_gate.py"],
            "evidence": ["atr_pct", "volatility_index", "PreMarketGate", "high_volatility"],
            "connection": "Limiar de entrada, regime e gate pré-mercado; unknown/high_volatility bloqueiam alinhamento.",
            "limitations": ["ATR%, desvio dos retornos e razão high-low são métricas distintas, não intercambiáveis."],
        },
        {
            "area": "technical_indicators", "status": "implemented_integrated_with_equivalent_formulas",
            "files": ["ai/feature_pipeline.py", "core/market_signals.py", "core/feature_pipeline.py", "core/candle_analysis.py"],
            "evidence": ["MODEL_FEATURE_COLUMNS", "MarketSignalCache", "FeaturePipeline", "ohlcv_features_v2"],
            "connection": "Schema canônico10 features usado em análise, cache e modelos; fórmula equivalente no sinal técnico.",
            "limitations": ["EMA/RSI/MACD/ATR têm cálculo separado no sinal core e cache; parity existente não justifica reescrita sem equivalência."],
        },
        {
            "area": "market_regime", "status": "implemented_metadata_only_multiplier",
            "files": ["core/regime_detector.py", "core/engine.py", "core/trend_alignment.py"],
            "evidence": ["engine503: detect", "engine504: multiplier logged", "grep: sem outro consumidor de action_multiplier"],
            "connection": "Classificação e índices chegam ao gate e snapshots; multiplicador1.2/0.8 é apenas log.",
            "limitations": ["Não ajustar sizing/sinais com o multiplicador na B17.1; decidir explicitamente em B17.2."],
        },
        {
            "area": "news_sentiment", "status": "implemented_integrated",
            "files": ["data/news_processor.py", "core/news_gate.py", "core/engine.py", "core/command_manager.py"],
            "evidence": ["aggregate_sentiment", "aggregate_trend_score", "filter_fresh_news_articles", "evaluate_news_gate"],
            "connection": "engine499–511 e sniper news gate; offline/unavailable em command_manager fecha entradas.",
            "limitations": ["B15 análise de candles histórica não inclui sentimento; offline e notícia vencida não viram notícia neutra saudável."],
        },
        {
            "area": "whale_liquidity", "status": "implemented_integrated_sniper_disabled_by_default",
            "files": ["ai/whale_detector.py", "core/manager.py", "core/sniper_engine.py"],
            "evidence": ["manager62: WhaleDetector", "sniper146: detect_whale_activity", "WHALE_ACTIVITY_SNIPER_THRESHOLD=0.8", "SNIPER_ENABLED=false"],
            "connection": "Sniper exige magnitude, direção, confluência, risco, fluxo e Gates; não é voto neural.",
            "limitations": ["Não chamado no loop principal; Sniper desligado por padrão, sem autostart nesta sessão."],
        },
        {
            "area": "feature_engineering", "status": "implemented_integrated_separate_context_contract",
            "files": ["ai/feature_pipeline.py", "core/feature_pipeline.py", "core/engine.py", "core/backtest_engine.py"],
            "evidence": ["FEATURE_SCHEMA_VERSION=ohlcv_features_v2", "engine405/420/455", "backtest192"],
            "connection": "10 features causais alimentam Transformer/LSTM/Ensemble; hash/schema registry existentes.",
            "limitations": ["Anatomy, padrões, S/R20, sentimento e multiplicador não são features de entrada dos modelos; não declarar isso como implementado."],
        },
        {
            "area": "historical_ingestion", "status": "implemented_integrated_readonly_db",
            "files": ["core/historical_catalog.py", "core/persisted_candles.py", "api/routers/market.py"],
            "evidence": ["docs/evidence/b16/ingestion.json", "B16 840 candles", "dataset_sha256"],
            "connection": "B16 catálogo/página/análise somente leitura; trading feed continua via market_connector.",
            "limitations": ["Não conectar automaticamente catálogo histórico ao broker/live loop; separação de execução é deliberada."],
        },
        {
            "area": "live_market_ingestion", "status": "implemented_integrated_simulated_by_default",
            "files": ["core/data_feeds.py", "execution/exchange_connector.py", "config/settings.py"],
            "evidence": ["BINANCE_MODE=simulated na B14 harness", "LIVE_TRADING_ENABLED=false", "MARKET_DATA_INGESTION_ENABLED=false", "B15 HTTP451 Testnet externo"],
            "connection": "Feed coleta quotes/book/histórico/news com validação de frescor, OHLCV e erros; testes usam doubles explícitos.",
            "limitations": ["Sem soak/latência/throughput operacional; Sandbox não homologa mercado real contínuo nem estabilidade Testnet."],
        },
        {
            "area": "pullback_strategy", "status": "implemented_integrated_gated",
            "files": ["core/pullback_strategy.py", "core/pullback_registry.py", "core/engine.py"],
            "evidence": ["PULLBACK_STRATEGY_ENABLED=true", "engine517–532", "engine596"],
            "connection": "EMA200, pivôs, toque, exaustão RSI/volume, trigger, stop/alvo; engine exige direção model==pullback.",
            "limitations": ["Confirmação técnica não substitui risco, votos, broker ou Gates; não é prova de edge."],
        },
        {
            "area": "order_flow", "status": "implemented_integrated",
            "files": ["core/flow_analysis.py", "core/market_signals.py", "core/sniper_engine.py", "core/microstructure.py"],
            "evidence": ["ORDER_FLOW_CONFIRMATION_REQUIRED=true", "analyze_order_flow", "estimate_entry_costs"],
            "connection": "Book imbalance/dominância no sinal; confirmação exigida e custo de spread/slippage no risco.",
            "limitations": ["Ausência de book não vira livro saudável; simulador usa bias explícito de fixture, não dados de mercado reais."],
        },
        {
            "area": "risk_voting_gates", "status": "implemented_integrated_preserved",
            "files": ["core/model_voting.py", "execution/trading_gates.py", "execution/order_manager.py", "risk/risk_ai.py"],
            "evidence": ["aggregate_model_votes", "minimum_available_weight=1.0", "G1–G12", "RiskAI.validate_order"],
            "connection": "engine468–488 → votos; engine856 risco; OrderManager boundary mantém Gates, kill switch, reconciliação e ledger.",
            "limitations": ["Nenhuma alteração de pesos/Gates nesta auditoria; modelos reais promovidos=0, produção BLOCKED."],
        },
        {
            "area": "decision_traceability", "status": "implemented_integrated_partial_unified_contract",
            "files": ["core/decision_snapshot.py", "core/engine.py", "core/command_manager.py"],
            "evidence": ["engine737: ai_observation", "engine803: decision_snapshot", "build_feed_hold_observation", "analyze_symbol execução=false"],
            "connection": "Shadow guarda features, votos, regime, sinais, risco, contexto e provenance; histórico B15 tem rota separada.",
            "limitations": ["Ainda não há relatório unificado BUY/SELL/HOLD/BLOCKED dos15 cenários com todos os campos do anexo; fica para B17.2."],
        },
    ]
    return {
        "schema": "b17_1_market_intelligence_audit_v1",
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "environment": "local_sandbox_static_audit",
        "phase": "B17.1",
        "production_eligible": False,
        "execution_authorized": False,
        "orders_sent": 0,
        "head": "649a763",
        "summary": {"audited_areas": len(items),
                    "implemented_areas": sum(item["status"] != "absent" for item in items),
                    "unavailable_named_chart_patterns": advanced_found,
                    "decision_engine_changed": False, "models_promoted": 0},
        "items": items,
        "review_boundary": "Auditoria não valida os15 cenários nem declara B17 concluída; próxima unidade B17.2.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    report = audit()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"schema": report["schema"], "items": len(report["items"]),
                      "output": str(args.output.relative_to(ROOT)), "orders_sent": 0}, indent=2))


if __name__ == "__main__":
    main()
