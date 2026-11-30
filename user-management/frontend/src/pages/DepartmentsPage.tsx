import { useState } from "react";
import type { SubmitEvent } from "react";

import AppHeader from "../components/AppHeader";
import Loader from "../components/Loader";
import useAuth from "../hooks/useAuth";
import useDepartments from "../hooks/useDepartments";
import { getErrorMessage } from "../services/apiClient";
import {
    createDepartment,
    deleteDepartment,
    renameDepartment,
} from "../services/departmentService";
import type { DepartmentDetails, StatusMessage } from "../types/user";
import { getPermissions } from "../utils/permissions";

const MIN_NAME_LENGTH = 2;
const MAX_NAME_LENGTH = 100;

// Same rules as the backend (DepartmentCreate), so most mistakes are caught
// before a request is sent. The backend still checks, and 409s duplicates.
function validateName(value: string): string | undefined {
    const name = value.trim();
    if (!name) {
        return "Department name is required";
    }
    if (name.length < MIN_NAME_LENGTH) {
        return `Department name must be at least ${MIN_NAME_LENGTH} characters`;
    }
    return undefined;
}

function formatDate(isoDate: string): string {
    return new Date(isoDate).toLocaleDateString();
}

function DepartmentsPage() {
    const { account } = useAuth();
    // Only hides buttons: the backend returns 403 to non-admins anyway.
    const { canManageDepartments } = getPermissions(account?.role);
    const { departments, loadStatus, errorMessage, reload } = useDepartments();

    const [message, setMessage] = useState<StatusMessage>();
    const [newName, setNewName] = useState("");
    const [newNameError, setNewNameError] = useState<string>();
    const [isCreating, setIsCreating] = useState(false);

    // Rename happens in place: one row at a time shows an input.
    const [renamingId, setRenamingId] = useState<number>();
    const [renameValue, setRenameValue] = useState("");
    const [renameError, setRenameError] = useState<string>();
    const [busyId, setBusyId] = useState<number>(); // row being saved or deleted

    const handleCreate = async (event: SubmitEvent<HTMLFormElement>) => {
        event.preventDefault();
        setMessage(undefined);

        const error = validateName(newName);
        setNewNameError(error);
        if (error) {
            return;
        }

        setIsCreating(true);
        try {
            const created = await createDepartment(newName.trim());
            setNewName("");
            setMessage({ type: "success", text: `Department "${created.name}" created.` });
            reload();
        } catch (apiError: unknown) {
            setMessage({ type: "error", text: getErrorMessage(apiError) });
        } finally {
            setIsCreating(false);
        }
    };

    const startRename = (department: DepartmentDetails) => {
        setMessage(undefined);
        setRenamingId(department.id);
        setRenameValue(department.name);
        setRenameError(undefined);
    };

    const cancelRename = () => {
        setRenamingId(undefined);
        setRenameError(undefined);
    };

    const saveRename = async (department: DepartmentDetails) => {
        const error = validateName(renameValue);
        setRenameError(error);
        if (error) {
            return;
        }

        setBusyId(department.id);
        setMessage(undefined);
        try {
            const renamed = await renameDepartment(department.id, renameValue.trim());
            setRenamingId(undefined);
            setMessage({ type: "success", text: `Renamed "${department.name}" to "${renamed.name}".` });
            reload();
        } catch (apiError: unknown) {
            setMessage({ type: "error", text: getErrorMessage(apiError) });
        } finally {
            setBusyId(undefined);
        }
    };

    const handleDelete = async (department: DepartmentDetails) => {
        if (!window.confirm(`Delete the department "${department.name}"?`)) {
            return;
        }

        setBusyId(department.id);
        setMessage(undefined);
        try {
            await deleteDepartment(department.id);
            if (renamingId === department.id) {
                cancelRename();
            }
            setMessage({ type: "success", text: `Department "${department.name}" deleted.` });
            reload();
        } catch (apiError: unknown) {
            // 409 while users are assigned: the API's message says how many and
            // what to do, so it is shown as it is.
            setMessage({
                type: "error",
                text: `Could not delete "${department.name}": ${getErrorMessage(apiError)}`,
            });
        } finally {
            setBusyId(undefined);
        }
    };

    return (
        <div className="container">
            <AppHeader />

            <h1>Departments</h1>

            {message && (
                <p className={`message ${message.type}`} role={message.type === "error" ? "alert" : "status"}>
                    {message.text}
                </p>
            )}

            {canManageDepartments && (
                <form className="card inline-form" onSubmit={handleCreate} noValidate>
                    <h2>Add Department</h2>

                    <div className="inline-fields">
                        <input
                            type="text"
                            aria-label="New department name"
                            placeholder="e.g. Engineering"
                            maxLength={MAX_NAME_LENGTH}
                            value={newName}
                            onChange={(e) => setNewName(e.target.value)}
                        />
                        <button type="submit" className="btn-primary" disabled={isCreating}>
                            {isCreating ? "Adding..." : "Add"}
                        </button>
                    </div>
                    {newNameError && <span className="error-text">{newNameError}</span>}
                </form>
            )}

            {loadStatus === "loading" && <Loader message="Loading departments..." />}

            {loadStatus === "error" && (
                <div>
                    <p className="message error">{errorMessage}</p>
                    <button onClick={reload}>Retry</button>
                </div>
            )}

            {loadStatus === "success" && (
                <div className="card">
                    <h2>Department List</h2>

                    {!canManageDepartments && (
                        <p className="muted">Only admins can add, rename or delete departments.</p>
                    )}

                    {departments.length === 0 ? (
                        <p className="muted">
                            {canManageDepartments
                                ? "No departments yet. Add one above."
                                : "No departments yet."}
                        </p>
                    ) : (
                        <div className="table-wrap">
                            <table>
                                <thead>
                                    <tr>
                                        <th>Name</th>
                                        <th>Users</th>
                                        <th>Created</th>
                                        {canManageDepartments && <th>Actions</th>}
                                    </tr>
                                </thead>

                                <tbody>
                                    {departments.map((department) => {
                                        const isRenaming = renamingId === department.id;
                                        const isBusy = busyId === department.id;

                                        return (
                                            <tr key={department.id}>
                                                <td>
                                                    {isRenaming ? (
                                                        <>
                                                            <input
                                                                type="text"
                                                                aria-label={`New name for ${department.name}`}
                                                                maxLength={MAX_NAME_LENGTH}
                                                                value={renameValue}
                                                                onChange={(e) => setRenameValue(e.target.value)}
                                                            />
                                                            {renameError && (
                                                                <span className="error-text">{renameError}</span>
                                                            )}
                                                        </>
                                                    ) : (
                                                        department.name
                                                    )}
                                                </td>
                                                <td>{department.user_count}</td>
                                                <td>{formatDate(department.created_at)}</td>
                                                {canManageDepartments && (
                                                    <td>
                                                        {isRenaming ? (
                                                            <>
                                                                <button
                                                                    className="btn-primary"
                                                                    onClick={() => void saveRename(department)}
                                                                    disabled={isBusy}
                                                                >
                                                                    {isBusy ? "Saving..." : "Save"}
                                                                </button>
                                                                <button onClick={cancelRename} disabled={isBusy}>
                                                                    Cancel
                                                                </button>
                                                            </>
                                                        ) : (
                                                            <>
                                                                <button
                                                                    onClick={() => startRename(department)}
                                                                    disabled={isBusy}
                                                                >
                                                                    Rename
                                                                </button>
                                                                <button
                                                                    className="btn-danger"
                                                                    onClick={() => void handleDelete(department)}
                                                                    disabled={isBusy}
                                                                >
                                                                    {isBusy ? "Deleting..." : "Delete"}
                                                                </button>
                                                            </>
                                                        )}
                                                    </td>
                                                )}
                                            </tr>
                                        );
                                    })}
                                </tbody>
                            </table>
                        </div>
                    )}
                </div>
            )}
        </div>
    );
}

export default DepartmentsPage;
