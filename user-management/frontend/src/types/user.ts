export interface Company {
    name: string;
}

export interface Department {
    id: number;
    name: string;
}

// What GET /departments returns for each department.
export interface DepartmentDetails extends Department {
    created_at: string;
    user_count: number; // active users in this department
}

export interface User {
    id: number;
    name: string;
    email: string;
    phone: string;
    city: string | null;
    company: Company;
    department: Department | null; // null when the user has no department
}

// What POST/PUT /users expect: the department is sent by id.
export type UserPayload = Omit<User, "id" | "department"> & {
    department_id: number | null;
};

export interface UserListResponse {
    items: User[];
    total: number;
    page: number;
    limit: number;
}

export interface UserQuery {
    search: string;
    departmentId: string; // "" = every department
    page: number;
    limit: number;
}

export interface FieldError {
    field: string;
    message: string;
}

export interface ApiErrorResponse {
    detail?: string;
    errors?: FieldError[];
}

export interface UserFormData {
    name: string;
    email: string;
    phone: string;
    city: string;
    company: string;
    department: string; // the department id as text, "" for no department
}

export type FormErrors = Partial<Record<keyof UserFormData, string>>;

export type LoadStatus = "loading" | "success" | "error";

export type MessageType = "success" | "error";

export interface StatusMessage {
    type: MessageType;
    text: string;
}
