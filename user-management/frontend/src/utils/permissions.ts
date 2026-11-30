import type { Role } from "../types/auth";

// What the UI shows for each role. This only hides buttons for a nicer
// experience: the backend checks the role on every request and returns 403,
// so editing this file can never give anyone more access.
//
// | Role   | Add / Edit | Delete |
// |--------|------------|--------|
// | admin  | yes        | yes    |
// | editor | yes        | no     |
// | viewer | no         | no     |

export interface Permissions {
    canEdit: boolean; // create and update users
    canDelete: boolean;
}

const PERMISSIONS: Record<Role, Permissions> = {
    admin: { canEdit: true, canDelete: true },
    editor: { canEdit: true, canDelete: false },
    viewer: { canEdit: false, canDelete: false },
};

const NONE: Permissions = { canEdit: false, canDelete: false };

export function getPermissions(role: Role | undefined): Permissions {
    // No account, or a role this version doesn't know: nothing, never everything.
    if (role && Object.hasOwn(PERMISSIONS, role)) {
        return PERMISSIONS[role];
    }
    return NONE;
}
