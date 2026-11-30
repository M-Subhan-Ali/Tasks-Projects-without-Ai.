// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import type { Role } from "../types/auth";
import type { User } from "../types/user";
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
    },
];

// Renders the table the way UsersPage does: with the permissions of the role.
function renderTableAs(role: Role) {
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
            onPageChange={() => {}}
            onEdit={() => {}}
            onDelete={() => {}}
            canEdit={canEdit}
            canDelete={canDelete}
        />
    );
}

const editButton = () => screen.queryByRole("button", { name: "Edit" });
const deleteButton = () => screen.queryByRole("button", { name: "Delete" });
const actionsColumn = () => screen.queryByRole("columnheader", { name: "Actions" });

afterEach(cleanup);

describe("UserTable buttons per role", () => {
    it("editor sees Edit but no Delete button", () => {
        renderTableAs("editor");

        expect(editButton()).not.toBeNull();
        expect(deleteButton()).toBeNull();
    });

    it("admin still sees Edit and Delete", () => {
        renderTableAs("admin");

        expect(actionsColumn()).not.toBeNull();
        expect(editButton()).not.toBeNull();
        expect(deleteButton()).not.toBeNull();
    });

    it("viewer still gets a read-only table", () => {
        renderTableAs("viewer");

        expect(actionsColumn()).toBeNull();
        expect(editButton()).toBeNull();
        expect(deleteButton()).toBeNull();
    });
});
