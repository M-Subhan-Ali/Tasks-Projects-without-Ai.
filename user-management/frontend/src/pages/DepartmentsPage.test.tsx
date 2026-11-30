// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AuthContext } from "../context/AuthContext";
import type { AuthContextValue } from "../context/AuthContext";
import { ApiError } from "../services/apiClient";
import * as departmentService from "../services/departmentService";
import type { Role } from "../types/auth";
import type { DepartmentDetails } from "../types/user";
import DepartmentsPage from "./DepartmentsPage";

// The page talks to the API only through departmentService: replace it.
vi.mock("../services/departmentService", () => ({
    getDepartments: vi.fn(),
    createDepartment: vi.fn(),
    renameDepartment: vi.fn(),
    deleteDepartment: vi.fn(),
}));
const api = vi.mocked(departmentService);

const CONFLICT_MESSAGE =
    "Cannot delete this department: 2 user(s) are still assigned to it. " +
    "Move them to another department or remove their department first.";

function department(id: number, name: string, userCount: number): DepartmentDetails {
    return { id, name, user_count: userCount, created_at: "2026-11-30T10:00:00Z" };
}

function renderPageAs(role: Role) {
    const auth: AuthContextValue = {
        account: { id: 1, email: `${role}@example.com`, role },
        status: "authenticated",
        notice: undefined,
        login: vi.fn(),
        logout: vi.fn(),
    };
    render(
        <MemoryRouter>
            <AuthContext.Provider value={auth}>
                <DepartmentsPage />
            </AuthContext.Provider>
        </MemoryRouter>
    );
}

const row = (name: string) => screen.getByRole("cell", { name }).closest("tr") as HTMLElement;

beforeEach(() => {
    api.getDepartments.mockResolvedValue([department(1, "Engineering", 2), department(2, "Sales", 0)]);
    vi.spyOn(window, "confirm").mockReturnValue(true);
});

afterEach(() => {
    cleanup();
    vi.clearAllMocks();
    vi.restoreAllMocks();
});

describe("DepartmentsPage", () => {
    it("lists departments with their user counts", async () => {
        renderPageAs("admin");

        expect(await screen.findByRole("cell", { name: "Engineering" })).not.toBeNull();
        expect(within(row("Engineering")).getByRole("cell", { name: "2" })).not.toBeNull();
        expect(within(row("Sales")).getByRole("cell", { name: "0" })).not.toBeNull();
    });

    it("creates a department and reloads the list", async () => {
        api.createDepartment.mockResolvedValue(department(3, "Marketing", 0));
        renderPageAs("admin");
        await screen.findByRole("cell", { name: "Engineering" });

        fireEvent.change(screen.getByLabelText("New department name"), { target: { value: "  Marketing " } });
        fireEvent.click(screen.getByRole("button", { name: "Add" }));

        expect(await screen.findByText('Department "Marketing" created.')).not.toBeNull();
        expect(api.createDepartment).toHaveBeenCalledWith("Marketing");
        expect(api.getDepartments).toHaveBeenCalledTimes(2); // loaded, then reloaded
    });

    it("checks the name before sending it", async () => {
        renderPageAs("admin");
        await screen.findByRole("cell", { name: "Engineering" });

        fireEvent.change(screen.getByLabelText("New department name"), { target: { value: "A" } });
        fireEvent.click(screen.getByRole("button", { name: "Add" }));

        expect(screen.getByText("Department name must be at least 2 characters")).not.toBeNull();
        expect(api.createDepartment).not.toHaveBeenCalled();
    });

    it("shows the API's message when the name is taken", async () => {
        api.createDepartment.mockRejectedValue(new ApiError("A department with this name already exists", 409));
        renderPageAs("admin");
        await screen.findByRole("cell", { name: "Engineering" });

        fireEvent.change(screen.getByLabelText("New department name"), { target: { value: "engineering" } });
        fireEvent.click(screen.getByRole("button", { name: "Add" }));

        expect((await screen.findByRole("alert")).textContent).toBe("A department with this name already exists");
    });

    it("renames a department in place", async () => {
        api.renameDepartment.mockResolvedValue(department(2, "Sales & Marketing", 0));
        renderPageAs("admin");
        await screen.findByRole("cell", { name: "Sales" });

        fireEvent.click(within(row("Sales")).getByRole("button", { name: "Rename" }));
        fireEvent.change(screen.getByLabelText("New name for Sales"), { target: { value: "Sales & Marketing" } });
        fireEvent.click(screen.getByRole("button", { name: "Save" }));

        expect(await screen.findByText('Renamed "Sales" to "Sales & Marketing".')).not.toBeNull();
        expect(api.renameDepartment).toHaveBeenCalledWith(2, "Sales & Marketing");
    });

    it("cancel leaves the name unchanged", async () => {
        renderPageAs("admin");
        await screen.findByRole("cell", { name: "Sales" });

        fireEvent.click(within(row("Sales")).getByRole("button", { name: "Rename" }));
        fireEvent.click(screen.getByRole("button", { name: "Cancel" }));

        expect(screen.queryByLabelText("New name for Sales")).toBeNull();
        expect(api.renameDepartment).not.toHaveBeenCalled();
    });

    it("deletes an empty department after confirming", async () => {
        api.deleteDepartment.mockResolvedValue(undefined);
        renderPageAs("admin");
        await screen.findByRole("cell", { name: "Sales" });

        fireEvent.click(within(row("Sales")).getByRole("button", { name: "Delete" }));

        expect(await screen.findByText('Department "Sales" deleted.')).not.toBeNull();
        expect(window.confirm).toHaveBeenCalledWith('Delete the department "Sales"?');
        expect(api.deleteDepartment).toHaveBeenCalledWith(2);
    });

    it("shows the 409 message clearly when users are still assigned", async () => {
        api.deleteDepartment.mockRejectedValue(new ApiError(CONFLICT_MESSAGE, 409));
        renderPageAs("admin");
        await screen.findByRole("cell", { name: "Engineering" });

        fireEvent.click(within(row("Engineering")).getByRole("button", { name: "Delete" }));

        const alert = await screen.findByRole("alert");
        expect(alert.className).toBe("message error");
        expect(alert.textContent).toBe(`Could not delete "Engineering": ${CONFLICT_MESSAGE}`);
        // The department is still listed.
        expect(screen.getByRole("cell", { name: "Engineering" })).not.toBeNull();
    });

    it("does nothing when the delete is not confirmed", async () => {
        vi.mocked(window.confirm).mockReturnValue(false);
        renderPageAs("admin");
        await screen.findByRole("cell", { name: "Sales" });

        fireEvent.click(within(row("Sales")).getByRole("button", { name: "Delete" }));

        expect(api.deleteDepartment).not.toHaveBeenCalled();
    });

    it.each(["editor", "viewer"] as const)("%s sees the list but cannot change it", async (role) => {
        renderPageAs(role);
        await screen.findByRole("cell", { name: "Engineering" });

        expect(screen.queryByLabelText("New department name")).toBeNull();
        expect(screen.queryByRole("columnheader", { name: "Actions" })).toBeNull();
        expect(screen.queryAllByRole("button", { name: /Rename|Delete/ })).toHaveLength(0);
        expect(screen.getByText("Only admins can add, rename or delete departments.")).not.toBeNull();
    });

    it("shows a retry when the list can't be loaded", async () => {
        api.getDepartments.mockRejectedValueOnce(new Error("Cannot connect to the server."));
        renderPageAs("admin");

        expect(await screen.findByText("Cannot connect to the server.")).not.toBeNull();
        fireEvent.click(screen.getByRole("button", { name: "Retry" }));
        await waitFor(() => expect(screen.getByRole("cell", { name: "Engineering" })).not.toBeNull());
    });
});
