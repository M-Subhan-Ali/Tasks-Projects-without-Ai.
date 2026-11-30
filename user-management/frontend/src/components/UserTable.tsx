import type { Department, User } from "../types/user";
import Pagination from "./Pagination";
import SearchInput from "./SearchInput";

interface UserTableProps {
    users: User[];
    total: number;
    page: number;
    totalPages: number;
    searchInput: string;
    isSearching: boolean; // a search text or a department filter is active
    onSearchChange: (value: string) => void;
    departments: Department[];
    departmentFilter: string; // department id, "" = all
    onDepartmentFilterChange: (value: string) => void;
    onPageChange: (page: number) => void;
    onEdit: (user: User) => void;
    onDelete: (user: User) => void;
    deletingUserId?: number;
    // Viewers get a read-only table: no Actions column.
    canEdit: boolean;
    // Editors can edit but not delete: no Delete button.
    canDelete: boolean;
}

// Presentational only: searching and paging happen on the server (see useUsers).
function UserTable({
    users,
    total,
    page,
    totalPages,
    searchInput,
    isSearching,
    onSearchChange,
    departments,
    departmentFilter,
    onDepartmentFilterChange,
    onPageChange,
    onEdit,
    onDelete,
    deletingUserId,
    canEdit,
    canDelete,
}: UserTableProps) {
    return (
        <div className="card">
            <h2>User List</h2>

            <div className="filters">
                <SearchInput
                    value={searchInput}
                    placeholder="Search by name or email..."
                    onChange={onSearchChange}
                />

                <select
                    className="filter-select"
                    aria-label="Filter by department"
                    value={departmentFilter}
                    onChange={(e) => onDepartmentFilterChange(e.target.value)}
                >
                    <option value="">All departments</option>
                    {departments.map((department) => (
                        <option key={department.id} value={String(department.id)}>
                            {department.name}
                        </option>
                    ))}
                </select>
            </div>

            <p className="muted">Total Records: {total}</p>

            {users.length === 0 ? (
                <p className="muted">
                    {isSearching
                        ? "No matching users found."
                        : canEdit
                          ? 'No users found. Click "Add User" to create one.'
                          : "No users found."}
                </p>
            ) : (
                <>
                    <div className="table-wrap">
                        <table>
                            <thead>
                                <tr>
                                    <th>Name</th>
                                    <th>Email</th>
                                    <th>Phone</th>
                                    <th>City</th>
                                    <th>Company</th>
                                    <th>Department</th>
                                    {canEdit && <th>Actions</th>}
                                </tr>
                            </thead>

                            <tbody>
                                {users.map((user) => (
                                    <tr key={user.id}>
                                        <td>{user.name}</td>
                                        <td>{user.email}</td>
                                        <td>{user.phone}</td>
                                        <td>{user.city ?? "—"}</td>
                                        <td>{user.company.name}</td>
                                        <td>{user.department?.name ?? "—"}</td>
                                        {canEdit && (
                                            <td>
                                                <button
                                                    onClick={() => onEdit(user)}
                                                    disabled={deletingUserId === user.id}
                                                >
                                                    Edit
                                                </button>

                                                {canDelete && (
                                                    <button
                                                        className="btn-danger"
                                                        onClick={() => onDelete(user)}
                                                        disabled={deletingUserId === user.id}
                                                    >
                                                        {deletingUserId === user.id
                                                            ? "Deleting..."
                                                            : "Delete"}
                                                    </button>
                                                )}
                                            </td>
                                        )}
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>

                    <Pagination
                        currentPage={page}
                        totalPages={totalPages}
                        onPageChange={onPageChange}
                    />
                </>
            )}
        </div>
    );
}

export default UserTable;
