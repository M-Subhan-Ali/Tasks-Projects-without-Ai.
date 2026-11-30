// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { Department, User, UserFormData } from "../types/user";
import UserForm from "./UserForm";

const DEPARTMENTS: Department[] = [
    { id: 1, name: "Engineering" },
    { id: 2, name: "Sales" },
];

const USER: User = {
    id: 7,
    name: "Ali Raza",
    email: "ali.raza@example.com",
    phone: "0321-1234567",
    city: "Lahore",
    company: { name: "Cloud Pacer" },
    department: { id: 1, name: "Engineering" },
};

function renderForm(user: User | undefined, departments: Department[] = DEPARTMENTS) {
    const onSubmit = vi.fn<(formData: UserFormData) => void>();
    render(
        <UserForm
            user={user}
            departments={departments}
            existingEmails={[]}
            isSubmitting={false}
            onSubmit={onSubmit}
            onCancel={() => {}}
        />
    );
    return onSubmit;
}

const departmentSelect = () => screen.getByLabelText<HTMLSelectElement>("Department (optional)");
const submit = (label: string) => fireEvent.click(screen.getByRole("button", { name: label }));

afterEach(cleanup);

describe("UserForm department", () => {
    it("lists 'No department' plus every department", () => {
        renderForm(undefined);

        const options = Array.from(departmentSelect().options).map((option) => option.text);
        expect(options).toEqual(["No department", "Engineering", "Sales"]);
        expect(departmentSelect().value).toBe("");
    });

    it("edit form starts with the user's department and keeps it on save", () => {
        const onSubmit = renderForm(USER);

        expect(departmentSelect().value).toBe("1");
        submit("Update User");

        expect(onSubmit).toHaveBeenCalledWith(expect.objectContaining({ department: "1" }));
    });

    it("sends the department that was picked", () => {
        const onSubmit = renderForm(USER);

        fireEvent.change(departmentSelect(), { target: { value: "2" } });
        submit("Update User");

        expect(onSubmit).toHaveBeenCalledWith(expect.objectContaining({ department: "2" }));
    });

    it("can remove the department", () => {
        const onSubmit = renderForm(USER);

        fireEvent.change(departmentSelect(), { target: { value: "" } });
        submit("Update User");

        expect(onSubmit).toHaveBeenCalledWith(expect.objectContaining({ department: "" }));
    });

    it("keeps the user's department even if the list failed to load", () => {
        const onSubmit = renderForm(USER, []);

        expect(departmentSelect().value).toBe("1");
        submit("Update User");

        expect(onSubmit).toHaveBeenCalledWith(expect.objectContaining({ department: "1" }));
    });
});
