import React from 'react';
import '../styles/Header.css';

function Header({ onLogout, userName }) {
    return (
        <header className="header">
            <div className="header-content">
                <h1 className="logo">ZIA Trader</h1>
                <nav className="nav-menu" aria-label="Principal">
                    <ul>
                        <li><a href="#status">Status</a></li>
                        <li><a href="#exchanges">Exchanges</a></li>
                        <li><a href="/">Dashboard completo</a></li>
                    </ul>
                </nav>
                <div className="header-user-panel">
                    <span className="header-user">{userName}</span>
                    <button type="button" className="logout-button" onClick={onLogout}>Sair</button>
                </div>
            </div>
        </header>
    );
}

export default Header;
