"""Local-only GUI for saving platform logins to Windows Credential Manager.

Passwords never enter SQLite, account inventory JSON, logs, the dashboard, or the repository.
This app does not log in to websites or grant permission for account automation.
"""
from __future__ import annotations

import json
import sys
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from microtask_monitor import credential_store  # noqa: E402

PLATFORMS_FILE = ROOT / "microtask_monitor" / "platforms.json"


def load_platforms() -> list[dict]:
    data = json.loads(PLATFORMS_FILE.read_text(encoding="utf-8"))
    return sorted(data.get("platforms", []), key=lambda item: item.get("name", "").casefold())


class CredentialVaultApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.platforms = load_platforms()
        self.by_label = {
            f"{p.get('name', p['id'])}  [{p['id']}]": p for p in self.platforms
        }
        self.root.title("Microtask Autopilot — Local Credential Vault")
        self.root.geometry("940x650")
        self.root.minsize(820, 560)

        self.platform_var = tk.StringVar()
        self.username_var = tk.StringVar()
        self.login_url_var = tk.StringVar()
        self.password_var = tk.StringVar()
        self.confirm_var = tk.StringVar()
        self.notes_var = tk.StringVar()
        self.status_var = tk.StringVar(value="Passwords are stored only in Windows Credential Manager.")

        self._build()
        self._refresh_accounts()

    def _build(self) -> None:
        outer = ttk.Frame(self.root, padding=16)
        outer.pack(fill="both", expand=True)

        ttk.Label(outer, text="Platform account credentials", font=("Segoe UI", 17, "bold")).pack(anchor="w")
        ttk.Label(
            outer,
            text=(
                "Enter credentials on this PC. Passwords are written directly to Windows Credential Manager; "
                "only account names and login URLs are kept in the local inventory. This does not bypass "
                "MFA/CAPTCHA or grant permission for automated website actions."
            ),
            wraplength=880,
        ).pack(anchor="w", pady=(6, 14))

        form = ttk.LabelFrame(outer, text="Add or update an account", padding=12)
        form.pack(fill="x")

        ttk.Label(form, text="Registered platform").grid(row=0, column=0, sticky="w", padx=(0, 8), pady=5)
        self.platform_combo = ttk.Combobox(
            form, textvariable=self.platform_var, values=list(self.by_label), state="readonly", width=65
        )
        self.platform_combo.grid(row=0, column=1, sticky="ew", pady=5)
        self.platform_combo.bind("<<ComboboxSelected>>", self._platform_selected)

        fields = [
            ("Username / account email", self.username_var, False),
            ("Official login URL", self.login_url_var, False),
            ("Password", self.password_var, True),
            ("Confirm password", self.confirm_var, True),
            ("Notes (optional)", self.notes_var, False),
        ]
        for row, (label, variable, masked) in enumerate(fields, start=1):
            ttk.Label(form, text=label).grid(row=row, column=0, sticky="w", padx=(0, 8), pady=5)
            entry = ttk.Entry(form, textvariable=variable, show="*" if masked else "")
            entry.grid(row=row, column=1, sticky="ew", pady=5)
        form.columnconfigure(1, weight=1)

        button_row = ttk.Frame(form)
        button_row.grid(row=6, column=1, sticky="e", pady=(8, 2))
        ttk.Button(button_row, text="Clear fields", command=self._clear_fields).pack(side="left", padx=4)
        ttk.Button(button_row, text="Save securely", command=self._save).pack(side="left", padx=4)

        records = ttk.LabelFrame(outer, text="Saved account inventory (passwords hidden)", padding=10)
        records.pack(fill="both", expand=True, pady=(14, 0))
        columns = ("platform", "username", "status", "updated")
        self.tree = ttk.Treeview(records, columns=columns, show="headings", height=10)
        for column, heading, width in (
            ("platform", "Platform", 220),
            ("username", "Account", 260),
            ("status", "Vault status", 150),
            ("updated", "Last updated (UTC)", 190),
        ):
            self.tree.heading(column, text=heading)
            self.tree.column(column, width=width, anchor="w")
        self.tree.pack(fill="both", expand=True)

        controls = ttk.Frame(records)
        controls.pack(fill="x", pady=(8, 0))
        ttk.Button(controls, text="Refresh", command=self._refresh_accounts).pack(side="left")
        ttk.Button(controls, text="Remove selected account", command=self._remove_selected).pack(side="right")

        ttk.Label(outer, textvariable=self.status_var, wraplength=880).pack(anchor="w", pady=(12, 0))

    def _platform_selected(self, _event=None) -> None:
        record = self.by_label.get(self.platform_var.get())
        if record:
            self.login_url_var.set(record.get("dashboard_url") or record.get("official_url") or "")

    def _clear_fields(self) -> None:
        self.username_var.set("")
        self.password_var.set("")
        self.confirm_var.set("")
        self.notes_var.set("")
        self.status_var.set("Fields cleared. Nothing was changed in the vault.")

    def _save(self) -> None:
        record = self.by_label.get(self.platform_var.get())
        if not record:
            messagebox.showwarning("Choose a platform", "Select one of the registered platforms first.")
            return
        username = self.username_var.get().strip()
        password = self.password_var.get()
        confirm = self.confirm_var.get()
        if not username or not password:
            messagebox.showwarning("Missing details", "Enter the account username/email and password.")
            return
        if password != confirm:
            messagebox.showwarning("Passwords do not match", "Re-enter the confirmation password.")
            return
        try:
            saved = credential_store.set_account_values(
                record["id"], username, password,
                login_url=self.login_url_var.get().strip(),
                notes=self.notes_var.get().strip(),
            )
        except Exception as exc:
            self.status_var.set(f"Save failed: {type(exc).__name__}: {exc}")
            messagebox.showerror("Credential vault error", str(exc))
            return
        self.password_var.set("")
        self.confirm_var.set("")
        self.status_var.set(
            f"Saved {saved['platform_id']} / {saved['username']} in Windows Credential Manager. Password fields cleared."
        )
        self._refresh_accounts()

    def _refresh_accounts(self) -> None:
        for item in self.tree.get_children():
            self.tree.delete(item)
        names = {p["id"]: p.get("name", p["id"]) for p in self.platforms}
        try:
            for record in credential_store.list_account_records():
                self.tree.insert(
                    "", "end",
                    iid=f"{record.get('platform_id')}|{record.get('username')}",
                    values=(
                        names.get(record.get("platform_id"), record.get("platform_id", "")),
                        record.get("username", ""),
                        record.get("status", "unknown"),
                        record.get("last_updated_at", "")[:19].replace("T", " "),
                    ),
                )
        except Exception as exc:
            self.status_var.set(f"Could not read account inventory: {type(exc).__name__}: {exc}")

    def _remove_selected(self) -> None:
        selected = self.tree.selection()
        if not selected:
            messagebox.showinfo("Select an account", "Choose an account row to remove.")
            return
        platform_id, username = selected[0].split("|", 1)
        if not messagebox.askyesno(
            "Remove saved login",
            f"Remove the saved password and account metadata for {platform_id} / {username}?",
        ):
            return
        try:
            credential_store.delete_account_values(platform_id, username)
        except Exception as exc:
            messagebox.showerror("Removal failed", str(exc))
            return
        self.status_var.set(f"Removed saved credentials for {platform_id}.")
        self._refresh_accounts()


def main() -> None:
    root = tk.Tk()
    CredentialVaultApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
