import { describe, expect, it } from "vitest";

import type { Role } from "../types/auth";
import { getPermissions } from "./permissions";

describe("getPermissions", () => {
    it("admin: add, edit and delete (unchanged)", () => {
        expect(getPermissions("admin")).toEqual({ canEdit: true, canDelete: true });
    });

    it("editor: add and edit, but no delete", () => {
        expect(getPermissions("editor")).toEqual({ canEdit: true, canDelete: false });
    });

    it("viewer: read only (unchanged)", () => {
        expect(getPermissions("viewer")).toEqual({ canEdit: false, canDelete: false });
    });

    it("no account or an unknown role gets nothing", () => {
        expect(getPermissions(undefined)).toEqual({ canEdit: false, canDelete: false });
        expect(getPermissions("superuser" as Role)).toEqual({ canEdit: false, canDelete: false });
    });
});
