
"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import Link from "next/link";
import AdminSectionNavigation from "../components/AdminSectionNavigation";
import ActionProgressBar from "@/components/ActionProgressBar";
import { useRouter } from "next/navigation";

const API_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

interface User {
  id: number;
  full_name: string;
  email: string;
  department?: string | null;
  role: "student" | "examiner" | "admin";
  is_active: boolean | null;
  created_by_user_id?: number | null;
  created_by_name?: string | null;
  created_by_role?: string | null;
}

type RoleFilter = "all" | User["role"];

export default function AdminUsersPage() {
  const router = useRouter();

  const [users, setUsers] = useState<User[]>([]);
  const [currentUserId, setCurrentUserId] = useState<number | null>(null);
  const [view, setView] = useState<"create" | "manage">("manage");

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    setView(params.get("view") === "create" ? "create" : "manage");
    const requestedStatus = params.get("status");
    if (requestedStatus === "active" || requestedStatus === "inactive") setStatusFilter(requestedStatus);
  }, []);
  const [roleFilter, setRoleFilter] = useState<RoleFilter>("all");
  const [statusFilter, setStatusFilter] = useState<"all" | "active" | "inactive">("all");
  const [searchTerm, setSearchTerm] = useState("");
  const [sortBy, setSortBy] = useState("name-asc");
  const [loading, setLoading] = useState(true);
  const [actionId, setActionId] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [createForm, setCreateForm] = useState({
    full_name: "",
    email: "",
    department: "",
    password: "",
    confirm_password: "",
    role: "student" as User["role"],
  });
  const [creatingUser, setCreatingUser] = useState(false);

  const getHeaders = useCallback(() => {
    const token = localStorage.getItem("examguard_access_token");

    if (!token) {
      router.replace("/login");
      return null;
    }

    return {
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/json",
    };
  }, [router]);

  const loadUsers = useCallback(async () => {
    setLoading(true);
    setError("");

    try {
      const headers = getHeaders();

      if (!headers) return;

      const meResponse = await fetch(`${API_URL}/users/me`, {
        method: "GET",
        headers,
        cache: "no-store",
      });
      if (meResponse.ok) {
        const me = await meResponse.json();
        setCurrentUserId(Number(me.id));
      }

      const response = await fetch(`${API_URL}/admin/users`, {
        method: "GET",
        headers,
      });

      if (response.status === 401 || response.status === 403) {
        router.replace("/login");
        return;
      }

      if (!response.ok) {
        throw new Error("Unable to load user accounts.");
      }

      const data = await response.json();

      const userList = Array.isArray(data)
        ? data
        : Array.isArray(data.users)
          ? data.users
          : null;

      if (!userList) {
        throw new Error("The server returned an unexpected user list.");
      }

      setUsers(userList);
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "An unexpected error occurred."
      );
    } finally {
      setLoading(false);
    }
  }, [getHeaders, router]);

  useEffect(() => {
    loadUsers();
  }, [loadUsers]);

  async function updateUserStatus(user: User) {
    const nextStatus = user.is_active !== true;

    const confirmed = window.confirm(
      `Are you sure you want to ${
        nextStatus ? "activate" : "deactivate"
      } ${user.full_name}'s account?`
    );

    if (!confirmed) return;

    setActionId(user.id);
    setError("");
    setMessage("");

    try {
      const headers = getHeaders();

      if (!headers) return;

      const response = await fetch(
        `${API_URL}/admin/users/${user.id}/status`,
        {
          method: "PATCH",
          headers,
          body: JSON.stringify({
            is_active: nextStatus,
          }),
        }
      );

      const data = await response.json().catch(() => ({}));

      if (!response.ok) {
        throw new Error(
          data.detail || "Unable to update this account."
        );
      }

      setMessage(
        `${user.full_name}'s account has been ${
          nextStatus ? "activated" : "deactivated"
        }.`
      );

      await loadUsers();
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "Unable to update account status."
      );
    } finally {
      setActionId(null);
    }
  }

  async function deleteUser(user: User) {
    const userRole = String(user.role || "").trim().toLowerCase();
    const confirmed = window.confirm(
      `Delete ${userRole} ${user.full_name} (${user.email})? Unfinished work and scheduled exams will be removed. Completed examinations, submissions, results, and grading history will be preserved and can be deleted later from Admin Management → Retained Data. The account will be anonymized and cannot log in.`
    );

    if (!confirmed) return;

    setActionId(user.id);
    setError("");
    setMessage("");

    try {
      const headers = getHeaders();

      if (!headers) return;

      const response = await fetch(
        `${API_URL}/admin/users/${user.id}/with-records`,
        {
          method: "DELETE",
          headers,
        }
      );

      const data = await response.json().catch(() => ({}));

      if (!response.ok) {
        throw new Error(
          data.detail || "Unable to delete this account."
        );
      }

      setMessage(data.message || `${user.full_name}'s account was deleted.`);
      await loadUsers();
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "Unable to delete account."
      );
    } finally {
      setActionId(null);
    }
  }

  async function createUser(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    setMessage("");

    if (createForm.password !== createForm.confirm_password) {
      setError("Passwords do not match.");
      return;
    }
    if (createForm.password.length < 8) {
      setError("Password must contain at least 8 characters.");
      return;
    }

    setCreatingUser(true);
    try {
      const headers = getHeaders();
      if (!headers) return;

      const response = await fetch(`${API_URL}/admin/users`, {
        method: "POST",
        headers,
        body: JSON.stringify({
          full_name: createForm.full_name.trim(),
          email: createForm.email.trim(),
          department: createForm.department.trim() || null,
          password: createForm.password,
          role: createForm.role,
        }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(data.detail || "Unable to create this account.");
      }

      setMessage(`${createForm.role[0].toUpperCase()}${createForm.role.slice(1)} account created successfully.`);
      setCreateForm({
        full_name: "",
        email: "",
        department: "",
        password: "",
        confirm_password: "",
        role: "student",
      });
      await loadUsers();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to create account.");
    } finally {
      setCreatingUser(false);
    }
  }

  const filteredUsers = (roleFilter === "all"
    ? users
    : users.filter((user) => String(user.role || "").trim().toLowerCase() === roleFilter))
    .filter((user) => statusFilter === "all" || (statusFilter === "active" ? user.is_active === true : user.is_active !== true))
    .filter((user) => !searchTerm.trim() || [user.full_name, user.email, user.department, user.role].some((value) => String(value || "").toLowerCase().includes(searchTerm.trim().toLowerCase())))
    .sort((a, b) => {
      if (sortBy === "name-desc") return b.full_name.localeCompare(a.full_name);
      if (sortBy === "department") return String(a.department || "").localeCompare(String(b.department || ""));
      if (sortBy === "role") return String(a.role || "").localeCompare(String(b.role || ""));
      if (sortBy === "status") return Number(Boolean(b.is_active)) - Number(Boolean(a.is_active));
      return a.full_name.localeCompare(b.full_name);
    });

  function statusLabel(isActive: boolean | null) {
    return isActive === true ? "Active" : "Inactive";
  }

  return (
    <main className="min-h-screen bg-slate-950 text-white">
      <header className="border-b border-white/10 bg-slate-900">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-6 py-5">
          <div>
            <Link href="/admin/dashboard" className="text-2xl font-bold">
              ExamGuard <span className="text-blue-400">AI</span>
            </Link>
            <p className="mt-1 text-sm text-slate-400">
              Administrator / {view === "create" ? "Creation" : "User Management"}
            </p>
          </div>

          <AdminSectionNavigation previousHref="/admin/sections/users" previousLabel="User Management" />
        </div>
      </header>

      <div className="mx-auto max-w-7xl px-6 py-10">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <h1 className="text-3xl font-bold">{view === "create" ? "Create User Account" : "User Management"}</h1>
            <p className="mt-2 text-slate-400">
              {view === "create" ? "Create Admin, Examiner, and Student accounts." : "View account status and activate, deactivate, or delete platform users."}
            </p>
          </div>

          {view === "manage" && <button
            type="button"
            onClick={loadUsers}
            disabled={loading}
            className="rounded-lg bg-blue-600 px-5 py-2.5 text-sm font-semibold transition hover:bg-blue-500 disabled:opacity-60"
          >
            {loading ? "Refreshing..." : "Refresh Users"}
          </button>}
        </div>

        {error && (
          <div
            role="alert"
            className="mt-6 rounded-xl border border-red-500/30 bg-red-500/10 px-5 py-4 text-sm text-red-300"
          >
            {error}
          </div>
        )}

        {message && (
          <div
            role="status"
            className="mt-6 rounded-xl border border-green-500/30 bg-green-500/10 px-5 py-4 text-sm text-green-300"
          >
            {message}
          </div>
        )}

        {view === "create" && <section className="mt-8 rounded-xl border border-white/10 bg-slate-900 p-5">
          <div className="mb-5">
            <h2 className="text-lg font-semibold">Create an account</h2>
            <p className="mt-1 text-sm text-slate-400">Create Student, Examiner, or Admin accounts using the existing secure account service.</p>
          </div>
          <form onSubmit={createUser} className="grid gap-4 sm:grid-cols-2">
            <label className="text-sm text-slate-300">
              Full name
              <input required minLength={2} maxLength={150} value={createForm.full_name} onChange={(event) => setCreateForm((current) => ({ ...current, full_name: event.target.value }))} className="mt-2 w-full rounded-lg border border-slate-700 bg-slate-800 px-3 py-2.5 text-white" placeholder="Full name" />
            </label>
            <label className="text-sm text-slate-300">
              Email address
              <input required type="email" maxLength={255} value={createForm.email} onChange={(event) => setCreateForm((current) => ({ ...current, email: event.target.value }))} className="mt-2 w-full rounded-lg border border-slate-700 bg-slate-800 px-3 py-2.5 text-white" placeholder="name@example.com" />
            </label>
            <label className="text-sm text-slate-300">
              Department (optional)
              <input maxLength={100} value={createForm.department} onChange={(event) => setCreateForm((current) => ({ ...current, department: event.target.value }))} className="mt-2 w-full rounded-lg border border-slate-700 bg-slate-800 px-3 py-2.5 text-white" placeholder="Department" />
            </label>
            <label className="text-sm text-slate-300">
              Account role
              <select value={createForm.role} onChange={(event) => setCreateForm((current) => ({ ...current, role: event.target.value as User["role"] }))} className="mt-2 w-full rounded-lg border border-slate-700 bg-slate-800 px-3 py-2.5 text-white">
                <option value="student">Student</option>
                <option value="examiner">Examiner</option>
                <option value="admin">Admin</option>
              </select>
            </label>
            <label className="text-sm text-slate-300">
              Password
              <input required type="password" minLength={8} maxLength={128} autoComplete="new-password" value={createForm.password} onChange={(event) => setCreateForm((current) => ({ ...current, password: event.target.value }))} className="mt-2 w-full rounded-lg border border-slate-700 bg-slate-800 px-3 py-2.5 text-white" placeholder="At least 8 characters" />
            </label>
            <label className="text-sm text-slate-300">
              Confirm password
              <input required type="password" minLength={8} maxLength={128} autoComplete="new-password" value={createForm.confirm_password} onChange={(event) => setCreateForm((current) => ({ ...current, confirm_password: event.target.value }))} className="mt-2 w-full rounded-lg border border-slate-700 bg-slate-800 px-3 py-2.5 text-white" placeholder="Re-enter password" />
            </label>
            <div className="sm:col-span-2">
              <ActionProgressBar active={creatingUser} label="Creating user account..." />
              <button type="submit" disabled={creatingUser} className="rounded-lg bg-blue-600 px-5 py-2.5 text-sm font-semibold text-white transition hover:bg-blue-500 disabled:cursor-not-allowed disabled:opacity-60">
                {creatingUser ? "Creating account..." : "Create account"}
              </button>
            </div>
          </form>
        </section>}

        {view === "manage" && <section className="mt-8 rounded-xl border border-white/10 bg-slate-900 p-5">
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div>
              <h2 className="font-semibold">Registered Accounts</h2>
              <p className="mt-1 text-sm text-slate-400">
                {filteredUsers.length} account(s) displayed
              </p>
            </div>

            <label className="flex items-center gap-3 text-sm text-slate-300">
              Filter by role

              <select
                value={roleFilter}
                onChange={(event) =>
                  setRoleFilter(event.target.value as RoleFilter)
                }
                className="rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 text-white outline-none focus:border-blue-500"
              >
                <option value="all">All roles</option>
                <option value="student">Students</option>
                <option value="examiner">Examiners</option>
                <option value="admin">Administrators</option>
              </select>
            </label>
            <input type="search" value={searchTerm} onChange={(event) => setSearchTerm(event.target.value)} placeholder="Search name, email, department" aria-label="Search users" className="rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 text-sm text-white" />
            <select value={sortBy} onChange={(event) => setSortBy(event.target.value)} aria-label="Sort users" className="rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 text-sm text-white">
              <option value="name-asc">Name A to Z</option><option value="name-desc">Name Z to A</option><option value="department">Department</option><option value="role">Role</option><option value="status">Status</option>
            </select>
          </div>

          {loading ? (
            <p className="py-12 text-center text-slate-400">
              Loading user accounts...
            </p>
          ) : filteredUsers.length === 0 ? (
            <p className="py-12 text-center text-slate-400">
              No user accounts found.
            </p>
          ) : (
            <div className="mt-6 overflow-x-auto">
              <table className="w-full min-w-[1000px] text-left text-sm">
                <thead>
                  <tr className="border-b border-white/10 text-slate-400">
                    <th className="px-4 py-3 font-medium">User</th>
                    <th className="px-4 py-3 font-medium">Created By</th>
                    <th className="px-4 py-3 font-medium">Department</th>
                    <th className="px-4 py-3 font-medium">Role</th>
                    <th className="px-4 py-3 font-medium">Status</th>
                    <th className="px-4 py-3 font-medium">Actions</th>
                  </tr>
                </thead>

                <tbody>
                  {filteredUsers.map((user) => (
                    <tr
                      key={user.id}
                      className="border-b border-white/5 last:border-0"
                    >
                      <td className="px-4 py-4">
                        <p className="font-semibold">{user.full_name}</p>
                        <p className="mt-1 text-xs text-slate-400">
                          {user.email}
                        </p>
                      </td>

                      <td className="px-4 py-4 text-slate-300">
                        <p className="font-medium">
                          {user.created_by_user_id === currentUserId
                            ? "You"
                            : user.created_by_name || "System / Initial Setup"}
                        </p>
                        {user.created_by_user_id !== currentUserId && user.created_by_role && (
                          <p className="mt-1 text-xs capitalize text-slate-400">{user.created_by_role}</p>
                        )}
                      </td>

                      <td className="px-4 py-4 text-slate-300">
                        {user.department || "—"}
                      </td>

                      <td className="px-4 py-4 capitalize text-slate-300">
                        {user.role}
                      </td>

                      <td className="px-4 py-4">
                        <span
                          className={
                            user.is_active === true
                              ? "rounded-full bg-green-500/10 px-3 py-1 text-xs font-medium text-green-300"
                              : "rounded-full bg-slate-700 px-3 py-1 text-xs font-medium text-slate-300"
                          }
                        >
                          {statusLabel(user.is_active)}
                        </span>
                      </td>

                      <td className="px-4 py-4">
                        <div className="flex flex-wrap gap-2">
                          <button
                            type="button"
                            onClick={() => updateUserStatus(user)}
                            disabled={actionId === user.id}
                            className="rounded-lg border border-blue-400/30 px-3 py-2 text-xs font-semibold text-blue-300 transition hover:bg-blue-500/10 disabled:opacity-50"
                          >
                            {user.is_active === true
                              ? "Deactivate"
                              : "Activate"}
                          </button>

                          <button
                            type="button"
                            onClick={() => deleteUser(user)}
                            disabled={actionId === user.id}
                            className="rounded-lg border border-red-400/30 px-3 py-2 text-xs font-semibold text-red-300 transition hover:bg-red-500/10 disabled:opacity-50"
                          >
                            Delete account
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>}
      </div>
    </main>
  );
}
