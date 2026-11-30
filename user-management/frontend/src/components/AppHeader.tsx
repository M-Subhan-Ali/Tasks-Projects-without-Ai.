import { NavLink } from "react-router-dom";

import useAuth from "../hooks/useAuth";

function AppHeader() {
    const { account, logout } = useAuth();

    if (!account) {
        return null;
    }

    return (
        <header className="app-header">
            <nav className="app-nav" aria-label="Main">
                {/* NavLink adds the "active" class to the link of the current page. */}
                <NavLink to="/" end>
                    Users
                </NavLink>
                <NavLink to="/departments">Departments</NavLink>
            </nav>

            <span>
                Signed in as <strong>{account.email}</strong>{" "}
                <span className={`role-badge role-${account.role}`}>{account.role}</span>
            </span>

            <button onClick={() => void logout()}>Logout</button>
        </header>
    );
}

export default AppHeader;
