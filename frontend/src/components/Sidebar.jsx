import React, { useState } from 'react';
import '../styles/Sidebar.css';

// Painéis existentes nesta versão; os demais vivem no dashboard completo em "/".
const PANELS = [
    { id: 'status', label: 'Status operacional' },
    { id: 'exchanges', label: 'Credenciais de exchange' },
];

function Sidebar() {
    const [isExpanded, setIsExpanded] = useState(true);

    return (
        <aside className={`sidebar ${isExpanded ? 'expanded' : 'collapsed'}`}>
            <button className="toggle-btn" onClick={() => setIsExpanded(!isExpanded)} aria-label="Alternar menu">
                ☰
            </button>
            <nav className="sidebar-nav" aria-label="Painéis">
                <ul>
                    {PANELS.map((panel) => (
                        <li key={panel.id}><a href={`#${panel.id}`}>{panel.label}</a></li>
                    ))}
                    <li><a href="/">Dashboard completo</a></li>
                </ul>
            </nav>
        </aside>
    );
}

export default Sidebar;
