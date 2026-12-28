import React from 'react';
import Card from './Card';
import '../styles/MainContent.css';

const fmt = (value, digits = 2) => (
    value === null || value === undefined || Number.isNaN(Number(value))
        ? '—'
        : Number(value).toLocaleString('pt-BR', { minimumFractionDigits: digits, maximumFractionDigits: digits })
);

function MainContent({ status }) {
    if (!status) {
        return (
            <main className="main-content">
                <div className="loading">Carregando status do sistema...</div>
            </main>
        );
    }

    const gates = status.gate_status?.gates || [];
    const models = status.models || [];

    return (
        <main className="main-content">
            <div className="content-header">
                <h2>Painel operacional</h2>
                <p>Ambiente: {status.safety?.environment || '—'} · broker: {status.broker?.mode || '—'} ({status.broker?.status || '—'})</p>
            </div>

            <div className="cards-grid">
                <Card title="Saldo (conta virtual)" value={fmt(status.balance)} />
                <Card title="Capital inicial" value={fmt(status.initial_capital)} />
                <Card title="P&amp;L do dia" value={fmt(status.daily_pnl)} />
                <Card title="Posições abertas" value={String((status.open_positions || []).length)} />
            </div>

            <div className="content-section">
                <h3>Posições abertas</h3>
                {(status.open_positions || []).length === 0 ? (
                    <p>Nenhuma posição aberta.</p>
                ) : (
                    <table className="positions-table">
                        <thead>
                            <tr><th>Ativo</th><th>Qtd.</th><th>Entrada</th><th>Atual</th><th>PnL</th></tr>
                        </thead>
                        <tbody>
                            {status.open_positions.map((p) => (
                                <tr key={p.symbol}>
                                    <td>{p.symbol}</td>
                                    <td>{fmt(p.quantity, 6)}</td>
                                    <td>{fmt(p.entry_price)}</td>
                                    <td>{fmt(p.current_price)}</td>
                                    <td>{fmt(p.unrealized_pnl)}</td>
                                </tr>
                            ))}
                        </tbody>
                    </table>
                )}
            </div>

            <div className="content-section">
                <h3>Gates de execução ({gates.filter((g) => g.passed === true).length}/{gates.length} aprovados)</h3>
                <ul className="gates-list">
                    {gates.map((g) => (
                        <li key={g.gate_id} className={g.passed ? 'gate-pass' : 'gate-block'}>
                            <strong>{g.gate_id}</strong> {g.status} — {g.reason}
                        </li>
                    ))}
                </ul>
            </div>

            <div className="content-section">
                <h3>Modelos de IA</h3>
                <p>{status.model_status === 'preflight_evidence_available' ? '' : 'Pré-requisitos de modelo não executados.'}</p>
                <ul>
                    {models.map((m) => (
                        <li key={m.model_id}>{m.model_id}: {m.result}{m.model_version ? ` (${m.model_version})` : ''}</li>
                    ))}
                </ul>
            </div>
        </main>
    );
}

export default MainContent;
