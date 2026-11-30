import type { DepartmentDetails } from "../types/user";
import { request } from "./apiClient";

// Every logged-in role may read departments. Creating, renaming and deleting
// is admin only: the backend returns 403 to anyone else.

export function getDepartments(): Promise<DepartmentDetails[]> {
    return request<DepartmentDetails[]>("/departments");
}

export function createDepartment(name: string): Promise<DepartmentDetails> {
    return request<DepartmentDetails>("/departments", {
        method: "POST",
        body: JSON.stringify({ name }),
    });
}

export function renameDepartment(id: number, name: string): Promise<DepartmentDetails> {
    return request<DepartmentDetails>(`/departments/${id}`, {
        method: "PATCH",
        body: JSON.stringify({ name }),
    });
}

// 409 while users are still assigned: the error message from the API says how
// many, and is shown to the admin as it is.
export function deleteDepartment(id: number): Promise<void> {
    return request<void>(`/departments/${id}`, { method: "DELETE" });
}
