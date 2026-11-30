import { describe, expect, it } from "vitest";

import type { Role } from "../types/auth";
import { getPermissions } from "./permissions";

const NOTHING = { canEdit: false, canDelete: false, canManageDepartments: false };

describe("getPermissions", () => {
    it("admin: add, edit and delete users, and manage departments (unchanged)", () => {
        expect(getPermissions("admin")).toEqual({ canEdit: true, canDelete: true, canManageDepartments: true });
    });

    it("editor: add and edit users, but no delete and no department changes", () => {
        expect(getPermissions("editor")).toEqual({ canEdit: true, canDelete: false, canManageDepartments: false });
    });

    it("viewer: read only (unchanged)", () => {
        expect(getPermissions("viewer")).toEqual(NOTHING);
    });

    it("no account or an unknown role gets nothing", () => {
        expect(getPermissions(undefined)).toEqual(NOTHING);
        expect(getPermissions("superuser" as Role)).toEqual(NOTHING);
    });
});
