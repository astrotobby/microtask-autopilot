"""Local-only GUI for saving platform account logins in Windows Credential Manager.

The registry panel is generated from platforms.json and shows all registered platforms.
Passwords never enter SQLite, account inventory JSON, logs, the dashboard, or the repository.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

try:  # Tk is an optional desktop dependency; registry loading is headless-safe.
    import tkinter as tk
    from tkinter import messagebox, ttk
except ModuleNotFoundError:  # pragma: no cover - exercised on minimal CI images
    tk = messagebox = ttk = None

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from microtask_monitor import connections, credential_store, db, policy  # noqa: E402

PLATFORMS_FILE = ROOT / "microtask_monitor" / "platforms.json"


def _require_tk() -> None:
    global tk, messagebox, ttk
    if tk is None:
        try:
            import tkinter as tk_module
            from tkinter import messagebox as messagebox_module, ttk as ttk_module
        except ModuleNotFoundError as exc:
            raise RuntimeError("The credential vault GUI requires the optional Python Tkinter package") from exc
        tk, messagebox, ttk = tk_module, messagebox_module, ttk_module


def load_connection_statuses(db_path: Path | str | None = None) -> dict[str, dict]:
    """Read connection state for every registered platform without loading any secret."""
    with db.session(db_path or db.DB_PATH) as conn:
        return {row["platform_id"]: row for row in connections.list_status(conn)}


def load_platforms() -> list[dict]:
    """Load every registered platform with its official URL and Kenya/access guidance."""
    data = json.loads(PLATFORMS_FILE.read_text(encoding="utf-8"))
    caps = policy.load_capabilities()
    result = []
    for source in data.get("platforms", []):
        item = dict(source)
        pid = str(item.get("id") or item.get("platform_id") or "")
        cap = caps.get(pid, {})
        eligibility = cap.get("country_eligibility") or {}
        kenya = str(eligibility.get("kenya") or "unverified")
        if kenya == "unsupported":
            kenya_label = "KENYA UNSUPPORTED"
        elif "unverified" in kenya or kenya == "unverified":
            kenya_label = "CHECK ELIGIBILITY"
        else:
            kenya_label = "TASK / ROLE CHECK"

        access = cap.get("access_class") or "prohibited_or_unverified"
        access_label = {
            "official_api_permitted": "DOCUMENTED API",
            "browser_automation_permitted": "BROWSER AUTOMATION PERMITTED",
            "human_assisted_only": "MANUAL ACCOUNT USE",
            "prohibited_or_unverified": "AUTOMATION NOT VERIFIED",
        }.get(access, "AUTOMATION NOT VERIFIED")

        # connections.login_url includes the registered official URL and the known Handshake fallback.
        url = item.get("dashboard_url") or item.get("official_url") or connections.login_url(pid) or ""
        item.update({
            "id": pid,
            "login_url": url,
            "kenya_status": kenya,
            "kenya_label": kenya_label,
            "access_class": access,
            "access_label": access_label,
            "access_note": cap.get("access_note") or eligibility.get("note") or "",
        })
        result.append(item)
    return sorted(result, key=lambda item: item.get("name", item["id"]).casefold())


class CredentialVaultApp:
    def __init__(self, root: tk.Tk):
        _require_tk()
        self.root = root
        self.platforms = load_platforms()
        self.by_id = {p["id"]: p for p in self.platforms}
        self.by_label = {f"{p.get('name', p['id'])}  [{p['id']}]": p for p in self.platforms}
        self.filtered_platforms = list(self.platforms)
        self.saved_accounts: list[dict] = []
        self.connection_statuses: dict[str, dict] = {}

        self.root.title("Microtask Autopilot - Platform Credential Vault")
        self.root.geometry("1120x760")
        self.root.minsize(980, 650)

        self.search_var = tk.StringVar()
        self.selected_platform_var = tk.StringVar()
        self.platform_name_var = tk.StringVar(value="Select a platform from the list.")
        self.login_url_var = tk.StringVar()
        self.eligibility_var = tk.StringVar()
        self.access_var = tk.StringVar()
        self.username_var = tk.StringVar()
        self.password_var = tk.StringVar()
        self.confirm_var = tk.StringVar()
        self.notes_var = tk.StringVar()
        self.status_var = tk.StringVar(
            value=f"{len(self.platforms)} registered platforms loaded. Passwords are stored only in Windows Credential Manager."
        )

        self._build()
        self._refresh_accounts()
        self._refresh_connections()
        self._populate_platforms()
        if self.platforms:
            first = self.platforms[0]["id"]
            self.platform_tree.selection_set(first)
            self._select_platform()

    def _build(self) -> None:
        outer = ttk.Frame(self.root, padding=14)
        outer.pack(fill="both", expand=True)

        ttk.Label(outer, text="Platform Credential Vault", font=("Segoe UI", 18, "bold")).pack(anchor="w")
        ttk.Label(
            outer,
            text=(
                f"All {len(self.platforms)} registered platforms are listed below. Select one, enter its username/email "
                "and password, then choose Save securely. Credentials stay on this PC in Windows Credential Manager."
            ),
            wraplength=1050,
        ).pack(anchor="w", pady=(5, 12))

        main = ttk.Panedwindow(outer, orient="horizontal")
        main.pack(fill="both", expand=True)

        left = ttk.LabelFrame(main, text=f"Registered platforms ({len(self.platforms)})", padding=9)
        right = ttk.LabelFrame(main, text="Account details", padding=12)
        main.add(left, weight=1)
        main.add(right, weight=2)

        ttk.Label(left, text="Search by name or platform ID").pack(anchor="w")
        search = ttk.Entry(left, textvariable=self.search_var)
        search.pack(fill="x", pady=(3, 8))
        self.search_var.trace_add("write", lambda *_: self._populate_platforms())

        tree_frame = ttk.Frame(left)
        tree_frame.pack(fill="both", expand=True)
        self.platform_tree = ttk.Treeview(
            tree_frame, columns=("platform", "kenya", "connection", "vault"), show="headings", height=22, selectmode="browse"
        )
        self.platform_tree.heading("platform", text="Platform")
        self.platform_tree.heading("kenya", text="Kenya")
        self.platform_tree.heading("connection", text="Connection")
        self.platform_tree.heading("vault", text="Vault")
        self.platform_tree.column("platform", width=150, anchor="w")
        self.platform_tree.column("kenya", width=105, anchor="center")
        self.platform_tree.column("connection", width=118, anchor="center")
        self.platform_tree.column("vault", width=58, anchor="center")
        yscroll = ttk.Scrollbar(tree_frame, orient="vertical", command=self.platform_tree.yview)
        self.platform_tree.configure(yscrollcommand=yscroll.set)
        self.platform_tree.pack(side="left", fill="both", expand=True)
        yscroll.pack(side="right", fill="y")
        self.platform_tree.tag_configure("unsupported", foreground="#a32626")
        self.platform_tree.tag_configure("check", foreground="#8a5a00")
        self.platform_tree.bind("<<TreeviewSelect>>", self._select_platform)

        ttk.Label(
            left,
            text="Connection is live sign-in state. Vault shows whether credentials are saved in Windows Credential Manager. Red = Kenya unsupported; amber = eligibility needs checking.",
            wraplength=340,
        ).pack(anchor="w", pady=(8, 0))

        ttk.Label(right, textvariable=self.platform_name_var, font=("Segoe UI", 14, "bold")).pack(anchor="w")
        ttk.Label(right, textvariable=self.eligibility_var, wraplength=600).pack(anchor="w", pady=(4, 2))
        ttk.Label(right, textvariable=self.access_var, wraplength=600).pack(anchor="w", pady=(0, 8))

        connection_actions = ttk.Frame(right)
        connection_actions.pack(fill="x", pady=(0, 10))
        self.open_login_button = ttk.Button(
            connection_actions, text="Open login in existing Chrome", command=self._open_login
        )
        self.open_login_button.pack(side="left", padx=(0, 6))
        self.confirm_login_button = ttk.Button(
            connection_actions, text="I'm signed in", command=self._confirm_signed_in
        )
        self.confirm_login_button.pack(side="left")
        self.connection_status_var = tk.StringVar(value="Connection status: not connected")
        ttk.Label(right, textvariable=self.connection_status_var, wraplength=600).pack(anchor="w", pady=(0, 8))

        form = ttk.Frame(right)
        form.pack(fill="x")
        form.columnconfigure(1, weight=1)

        ttk.Label(form, text="Official login URL").grid(row=0, column=0, sticky="w", padx=(0, 10), pady=5)
        url_entry = ttk.Entry(form, textvariable=self.login_url_var)
        url_entry.grid(row=0, column=1, sticky="ew", pady=5)

        fields = [
            ("Username / account email", self.username_var, ""),
            ("Password", self.password_var, "*"),
            ("Confirm password", self.confirm_var, "*"),
            ("Notes (optional)", self.notes_var, ""),
        ]
        for row, (label, variable, mask) in enumerate(fields, start=1):
            ttk.Label(form, text=label).grid(row=row, column=0, sticky="w", padx=(0, 10), pady=6)
            ttk.Entry(form, textvariable=variable, show=mask).grid(row=row, column=1, sticky="ew", pady=6)

        buttons = ttk.Frame(form)
        buttons.grid(row=5, column=1, sticky="e", pady=(12, 4))
        ttk.Button(buttons, text="Clear fields", command=self._clear_fields).pack(side="left", padx=4)
        ttk.Button(buttons, text="Save securely", command=self._save).pack(side="left", padx=4)

        ttk.Separator(right).pack(fill="x", pady=12)
        ttk.Label(right, text="Saved logins", font=("Segoe UI", 11, "bold")).pack(anchor="w")
        saved_frame = ttk.Frame(right)
        saved_frame.pack(fill="both", expand=True, pady=(6, 0))
        columns = ("platform", "username", "status", "updated")
        self.saved_tree = ttk.Treeview(saved_frame, columns=columns, show="headings", height=9)
        for col, heading, width in (
            ("platform", "Platform", 160),
            ("username", "Account", 190),
            ("status", "Vault status", 110),
            ("updated", "Updated (UTC)", 140),
        ):
            self.saved_tree.heading(col, text=heading)
            self.saved_tree.column(col, width=width, anchor="w")
        saved_scroll = ttk.Scrollbar(saved_frame, orient="vertical", command=self.saved_tree.yview)
        self.saved_tree.configure(yscrollcommand=saved_scroll.set)
        self.saved_tree.pack(side="left", fill="both", expand=True)
        saved_scroll.pack(side="right", fill="y")

        controls = ttk.Frame(right)
        controls.pack(fill="x", pady=(7, 0))
        ttk.Button(controls, text="Refresh", command=self._refresh_accounts).pack(side="left")
        ttk.Button(controls, text="Remove selected login", command=self._remove_selected).pack(side="right")

        ttk.Label(outer, textvariable=self.status_var, wraplength=1050).pack(anchor="w", pady=(10, 0))

    def _refresh_connections(self) -> None:
        try:
            self.connection_statuses = load_connection_statuses()
        except Exception as exc:
            self.connection_statuses = {}
            self.status_var.set(f"Could not read connection status: {type(exc).__name__}: {exc}")
        if self.selected_platform_var.get():
            self._update_connection_actions(self.selected_platform_var.get())

    def _update_connection_actions(self, pid: str) -> None:
        state = self.connection_statuses.get(pid) or {}
        status = state.get("status", "not_connected")
        labels = {
            "connected_verified": "Verified by API",
            "connected_user_confirmed": "Signed in (you confirmed)",
            "check_due": "Check sign-in",
            "login_in_progress": "Login in progress",
            "needs_user_action": "Your action required",
            "not_connected": "Not connected",
            "blocked": "Blocked",
        }
        self.connection_status_var.set(f"Connection status: {labels.get(status, status)}")
        blocked = status == "blocked"
        active = status in ("connected_verified", "connected_user_confirmed")
        opening = status == "login_in_progress"
        self.open_login_button.configure(state="disabled" if blocked or active or opening else "normal")
        self.confirm_login_button.configure(state="normal" if opening or status in ("check_due", "needs_user_action") else "disabled")

    def _open_login(self) -> None:
        pid = self.selected_platform_var.get()
        record = self.by_id.get(pid)
        if not record:
            messagebox.showwarning("Choose a platform", "Select a registered platform first.")
            return
        try:
            browser = connections.find_browser()
            if not browser:
                raise connections.ConnectionError_("Google Chrome was not found.")
            with db.session(db.DB_PATH) as conn:
                result = connections.open_login(conn, pid, browser=browser)
            self.status_var.set(
                f"Opened {record['name']} in your existing Chrome Default session. "
                "Sign in yourself, then return here and click I'm signed in."
            )
            self._refresh_connections()
            self._update_connection_actions(pid)
        except Exception as exc:
            self.status_var.set(f"Could not open {record['name']}: {type(exc).__name__}: {exc}")
            messagebox.showerror("Could not open sign-in", str(exc))

    def _confirm_signed_in(self) -> None:
        pid = self.selected_platform_var.get()
        record = self.by_id.get(pid)
        if not record:
            messagebox.showwarning("Choose a platform", "Select a registered platform first.")
            return
        if not messagebox.askyesno(
            "Confirm sign-in",
            f"Confirm that YOU are signed in to {record['name']} in your existing Google Chrome window? "
            "This records your confirmation; it does not grant permission to automate account activity."
        ):
            return
        try:
            with db.session(db.DB_PATH) as conn:
                connections.confirm_signed_in(conn, pid, confirmed_by_user=True)
            self.status_var.set(f"{record['name']} marked connected (confirmed by you).")
            self._refresh_connections()
            self._update_connection_actions(pid)
            self._populate_platforms()
        except Exception as exc:
            self.status_var.set(f"Could not confirm {record['name']}: {type(exc).__name__}: {exc}")
            messagebox.showerror("Connection confirmation failed", str(exc))

    def _populate_platforms(self) -> None:
        query = self.search_var.get().strip().casefold()
        self.filtered_platforms = [
            p for p in self.platforms
            if not query or query in p["name"].casefold() or query in p["id"].casefold()
        ]
        for iid in self.platform_tree.get_children():
            self.platform_tree.delete(iid)
        saved_ids = {a.get("platform_id") for a in self.saved_accounts}
        for p in self.filtered_platforms:
            tag = "unsupported" if p["kenya_status"] == "unsupported" else (
                "check" if p["kenya_label"] == "CHECK ELIGIBILITY" else ""
            )
            self.platform_tree.insert(
                "", "end", iid=p["id"], tags=(tag,) if tag else (),
                values=(
                    p.get("name", p["id"]),
                    p["kenya_label"],
                    self._connection_label(p["id"]),
                    "Saved" if p["id"] in saved_ids else "Empty",
                ),
            )
        selected = self.selected_platform_var.get()
        if selected and self.platform_tree.exists(selected):
            self.platform_tree.selection_set(selected)

    def _connection_label(self, pid: str) -> str:
        status = (self.connection_statuses.get(pid) or {}).get("status", "not_connected")
        return {
            "connected_verified": "API verified",
            "connected_user_confirmed": "Confirmed",
            "check_due": "Check due",
            "login_in_progress": "Login running",
            "needs_user_action": "Action needed",
            "not_connected": "Not connected",
            "blocked": "Blocked",
        }.get(status, status)

    def _select_platform(self, _event=None) -> None:
        selection = self.platform_tree.selection()
        if not selection:
            return
        pid = selection[0]
        p = self.by_id.get(pid)
        if not p:
            return
        self.selected_platform_var.set(pid)
        self.platform_name_var.set(f"{p.get('name', pid)}  [{pid}]")
        self.login_url_var.set(p.get("login_url") or "")
        self.eligibility_var.set(f"Kenya eligibility: {p['kenya_label']}. {p['access_note']}")
        self.access_var.set(f"Account access: {p['access_label']}. This is separate from permission to automate platform actions.")
        self._update_connection_actions(pid)

        existing = [a for a in self.saved_accounts if a.get("platform_id") == pid]
        self.username_var.set(existing[0].get("username", "") if len(existing) == 1 else "")
        self.password_var.set("")
        self.confirm_var.set("")
        self.notes_var.set("")
        if len(existing) > 1:
            self.status_var.set(f"{p['name']}: {len(existing)} login records saved. Select one in Saved logins to review its account name.")

    def _clear_fields(self) -> None:
        self.username_var.set("")
        self.password_var.set("")
        self.confirm_var.set("")
        self.notes_var.set("")
        self.status_var.set("Fields cleared. Nothing was changed in the vault.")

    def _save(self) -> None:
        pid = self.selected_platform_var.get()
        record = self.by_id.get(pid)
        if not record:
            messagebox.showwarning("Choose a platform", "Select one of the registered platforms first.")
            return
        username = self.username_var.get().strip()
        password = self.password_var.get()
        confirm = self.confirm_var.get()
        if not username or not password:
            messagebox.showwarning("Missing details", "Enter the username/email and password.")
            return
        if password != confirm:
            messagebox.showwarning("Passwords do not match", "Re-enter the confirmation password.")
            return
        try:
            saved = credential_store.set_account_values(
                pid, username, password,
                login_url=self.login_url_var.get().strip(),
                notes=self.notes_var.get().strip(),
            )
        except Exception as exc:
            self.status_var.set(f"Save failed: {type(exc).__name__}: {exc}")
            messagebox.showerror("Credential vault error", str(exc))
            return
        self.password_var.set("")
        self.confirm_var.set("")
        self.status_var.set(f"Saved {record['name']} / {saved['username']} in Windows Credential Manager. Password fields cleared.")
        self._refresh_accounts()

    def _refresh_accounts(self) -> None:
        for iid in self.saved_tree.get_children():
            self.saved_tree.delete(iid)
        try:
            self.saved_accounts = credential_store.list_account_records()
            names = {p["id"]: p.get("name", p["id"]) for p in self.platforms}
            for index, record in enumerate(self.saved_accounts):
                pid = record.get("platform_id", "")
                username = record.get("username", "")
                iid = f"{index}:{pid}:{username}"
                self.saved_tree.insert(
                    "", "end", iid=iid,
                    values=(
                        names.get(pid, pid),
                        username,
                        record.get("status", "unknown"),
                        record.get("last_updated_at", "")[:19].replace("T", " "),
                    ),
                )
        except Exception as exc:
            self.saved_accounts = []
            self.status_var.set(f"Could not read account inventory: {type(exc).__name__}: {exc}")
        self._refresh_connections()
        self._populate_platforms()

    def _remove_selected(self) -> None:
        selected = self.saved_tree.selection()
        if not selected:
            messagebox.showinfo("Select a login", "Choose a saved login row to remove.")
            return
        index = int(selected[0].split(":", 1)[0])
        record = self.saved_accounts[index]
        pid, username = record["platform_id"], record["username"]
        if not messagebox.askyesno("Remove saved login", f"Remove the saved password and account metadata for {pid} / {username}?"):
            return
        try:
            credential_store.delete_account_values(pid, username)
        except Exception as exc:
            messagebox.showerror("Removal failed", str(exc))
            return
        self.status_var.set(f"Removed saved credentials for {pid}.")
        self._refresh_accounts()


def main() -> None:
    _require_tk()
    root = tk.Tk()
    CredentialVaultApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
