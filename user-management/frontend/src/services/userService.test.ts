import { afterEach, describe, expect, it, vi } from "vitest";

import { request } from "./apiClient";
import { getUsers } from "./userService";

// Only the URL matters here, so the HTTP layer is replaced with a spy.
vi.mock("./apiClient", () => ({ request: vi.fn(() => Promise.resolve({ items: [], total: 0, page: 1, limit: 5 })) }));

afterEach(() => {
    vi.mocked(request).mockClear();
});

describe("getUsers", () => {
    it("asks the server to filter by department", async () => {
        await getUsers({ search: "", departmentId: "3", page: 1, limit: 5 });

        expect(request).toHaveBeenCalledWith("/users?page=1&limit=5&department_id=3");
    });

    it("sends no department_id for 'All departments'", async () => {
        await getUsers({ search: "ali", departmentId: "", page: 2, limit: 5 });

        expect(request).toHaveBeenCalledWith("/users?page=2&limit=5&search=ali");
    });
});
