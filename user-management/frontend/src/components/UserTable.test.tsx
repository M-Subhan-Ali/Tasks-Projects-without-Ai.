// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { Role } from "../types/auth";
import type { Department, User } from "../types/user";
import { getPermissions } from "../utils/permissions";
import UserTable from "./UserTable";

const USERS: User[] = [
    {
        id: 1,
        name: "Ali Raza",
        email: "ali.raza@example.com",
        phone: "0321-1234567",
        city: "Lahore",
        company: { name: "Cloud Pacer" },
        department: { id: 3, name: "Engineering" },
    },
    {
        id: 2,
        name: "Sara Khan",
        email: "sara@example.com",
        phone: "0300-7654321",
        city: null,
        company: { name: "Tech Life" },
        department: null,
    },
];

const DEPARTMENTS: Department[] = [
    { id: 3, name: "Engineering" },
    { id: 4, name: "Sales" },
];

// Renders the table the way UsersPage does: with the permissions of the role.
function renderTableAs(
    role: Role,
    filter: { departmentFilter?: string; onDepartmentFilterChange?: (value: string) => void } = {}
) {
    const { canEdit, canDelete } = getPermissions(role);
    render(
        <UserTable
            users={USERS}
            total={USERS.length}
            page={1}
            totalPages={1}
            searchInput=""
            isSearching={false}
            onSearchChange={() => {}}
            departments={DEPARTMENTS}
            departmentFilter={filter.departmentFilter ?? ""}
            onDepartmentFilterChange={filter.onDepartmentFilterChange ?? (() => {})}
            onPageChange={() => {}}
            onEdit={() => {}}
            onDelete={() => {}}
            canEdit={canEdit}
            canDelete={canDelete}
        />
    );
}

const editButtons = () => screen.queryAllByRole("button", { name: "Edit" });
const deleteButtons = () => screen.queryAllByRole("button", { name: "Delete" });
const actionsColumn = () => screen.queryByRole("columnheader", { name: "Actions" });

afterEach(cleanup);

describe("UserTable buttons per role", () => {
    it("editor sees Edit but no Delete button", () => {
        renderTableAs("editor");

        expect(editButtons()).toHaveLength(USERS.length);
        expect(deleteButtons()).toHaveLength(0);
    });

    it("admin still sees Edit and Delete", () => {
        renderTableAs("admin");

        expect(actionsColumn()).not.toBeNull();
        expect(editButtons()).toHaveLength(USERS.length);
        expect(deleteButtons()).toHaveLength(USERS.length);
    });

    it("viewer still gets a read-only table", () => {
        renderTableAs("viewer");

        expect(actionsColumn()).toBeNull();
        expect(editButtons()).toHaveLength(0);
        expect(deleteButtons()).toHaveLength(0);
    });
});

describe("UserTable department column", () => {
    it("shows the department name, or a dash when there is none", () => {
        renderTableAs("viewer");

        expect(screen.getByRole("columnheader", { name: "Department" })).not.toBeNull();
        const [, aliRow, saraRow] = screen.getAllByRole("row");
        expect(aliRow.textContent).toContain("Engineering");
        expect(saraRow.textContent).toContain("Tech Life—");
    });
});

describe("UserTable department filter", () => {
    const filterSelect = () => screen.getByLabelText<HTMLSelectElement>("Filter by department");

    it("offers 'All departments' plus every department", () => {
        renderTableAs("viewer");

        const options = Array.from(filterSelect().options).map((option) => option.text);
        expect(options).toEqual(["All departments", "Engineering", "Sales"]);
        expect(filterSelect().value).toBe("");
    });

    it("reports the chosen department id, and '' for all", () => {
        const onDepartmentFilterChange = vi.fn();
        // Starts on Engineering, so both "4" and "" are real changes.
        renderTableAs("viewer", { departmentFilter: "3", onDepartmentFilterChange });

        fireEvent.change(filterSelect(), { target: { value: "4" } });
        fireEvent.change(filterSelect(), { target: { value: "" } });

        expect(onDepartmentFilterChange.mock.calls).toEqual([["4"], [""]]);
    });

    it("shows the active filter", () => {
        renderTableAs("viewer", { departmentFilter: "3" });

        expect(filterSelect().value).toBe("3");
    });
});
