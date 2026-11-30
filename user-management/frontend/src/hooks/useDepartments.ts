import { useEffect, useState } from "react";

import { getErrorMessage } from "../services/apiClient";
import { getDepartments } from "../services/departmentService";
import type { DepartmentDetails, LoadStatus } from "../types/user";

// Loads the departments (with their user counts). Used for the dropdowns on
// the users page and for the list on the departments page; reload() fetches
// them again after a change.
function useDepartments() {
    const [departments, setDepartments] = useState<DepartmentDetails[]>([]);
    const [loadStatus, setLoadStatus] = useState<LoadStatus>("loading");
    const [errorMessage, setErrorMessage] = useState("");
    const [reloadCount, setReloadCount] = useState(0);

    useEffect(() => {
        let isCancelled = false;

        getDepartments()
            .then((data) => {
                if (!isCancelled) {
                    setDepartments(data);
                    setLoadStatus("success");
                }
            })
            .catch((error: unknown) => {
                if (!isCancelled) {
                    setErrorMessage(getErrorMessage(error));
                    setLoadStatus("error");
                }
            });

        return () => {
            isCancelled = true;
        };
    }, [reloadCount]);

    const reload = () => {
        setReloadCount((count) => count + 1);
    };

    return { departments, loadStatus, errorMessage, reload };
}

export default useDepartments;
