import type { FieldValues, Path, UseFormSetError } from "react-hook-form";
import type { ApiError } from "@/lib/api";

/** Map server validation pointers ("/title") onto form fields. Returns true if any matched. */
export function applyServerErrors<T extends FieldValues>(
  error: ApiError,
  setError: UseFormSetError<T>,
): boolean {
  let matched = false;
  for (const f of error.fields) {
    const name = f.pointer.replace(/^\//, "").split("/")[0];
    if (name) {
      setError(name as Path<T>, { message: f.message });
      matched = true;
    }
  }
  return matched;
}
