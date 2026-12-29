import React, { useState } from 'react';
import '../styles/Sidebar.css';

const PANELS = [
    { id: 'status', label: 'Status & Portfólio' },
    { id: 'market', label: 'Mercado & Decisões IA' },
    { id: 'ledger', label: 'Ledger & Reconciliação' },
    { id: 'exchanges', label: 'Credenciais de Exchange' },
    { id: 'security', label: 'Sessões, MFA & Passkeys' },
    { id: 'emergency', label: 'Saúde & Emergência' },
];

function Sidebar({ activePanel = 'status', onSelectPanel }) {
    const [isExpanded, setIsExpanded] = useState(true);

    return (
        <aside className={`sidebar ${isExpanded ? 'expanded' : 'collapsed'}`}>
            <button className="toggle-btn" onClick={() => setIsExpanded(!isExpanded)} aria-label="Alternar menu">
                ☰
            </button>
            <nav className="sidebar-nav" aria-label="Painéis">
                <ul>
                    {PANELS.map((panel) => (
                        <li key={panel.id} className={activePanel === panel.id ? 'active' : ''}>
                            <a
                                href={`#${panel.id}`}
                                onClick={(e) => {
                                    if (onSelectPanel) {
                                        e.preventDefault();
                                        onSelectPanel(panel.id);
                                    }
                                }}
                            >
                                {panel.label}
                            </a>
                        </li>
                    ))}
                    <li><a href="/">Dashboard completo</a></li>
                </ul>
            </nav>
        </aside>
    );
}

export default Sidebar;
