"use client";

import { useState } from "react";
import { ApiError, send, useApi } from "@/lib/api";
import { dateTime, timeAgo } from "@/lib/format";
import { Empty, Pane, PaneError, SkRows } from "@/components/term";

export type AdminUser = {
  id: number;
  email: string;
  name: string | null;
  is_admin: boolean;
  created_at: string;
  last_login_at: string | null;
  watchlist: number;
  holdings: number;
};

/** Accounts on the site. The API allows this only for admins (archiver set-admin). */
export function AdminView() {
  const users = useApi<{ items: AdminUser[] }>("/api/admin/users", { refreshInterval: 0 });
  const me = useApi<{ id: number }>("/api/account", { refreshInterval: 0 });
  const items = users.data?.items ?? [];
  const forbidden = users.error instanceof ApiError && users.error.status === 403;

  return (
    <div className="grid-term">
      <Pane
        title="Accounts"
        right={users.data ? `${items.length} TOTAL` : null}
        style={{ flex: 1 }}
      >
        <div className="body">
          {forbidden ? (
            <Empty>ADMINS ONLY. THIS ACCOUNT CAN&apos;T VIEW OR MANAGE OTHER ACCOUNTS.</Empty>
          ) : users.error && !users.data ? (
            <PaneError error={users.error} onRetry={() => users.mutate()} />
          ) : !users.data ? (
            <SkRows rows={5} h={34} />
          ) : !items.length ? (
            <Empty>NO ACCOUNTS YET.</Empty>
          ) : (
            <table className="tbl" style={{ minWidth: 720 }}>
              <thead>
                <tr>
                  <th className="l">EMAIL</th>
                  <th className="l">NAME</th>
                  <th>JOINED</th>
                  <th>LAST SIGN-IN</th>
                  <th>WATCHING</th>
                  <th>LOTS</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {items.map((u) => (
                  <UserRow key={u.id} user={u} self={u.id === me.data?.id} onDeleted={() => users.mutate()} />
                ))}
              </tbody>
            </table>
          )}
        </div>
      </Pane>
    </div>
  );
}

function UserRow({ user, self, onDeleted }: { user: AdminUser; self: boolean; onDeleted: () => void }) {
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function remove() {
    setBusy(true);
    setError(null);
    try {
      await send("DELETE", `/api/admin/users/${user.id}`);
      onDeleted();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setBusy(false);
    }
  }

  return (
    <tr>
      <td className="l" style={{ fontWeight: 600 }}>
        {user.email}
        {user.is_admin ? <span className="amb m" style={{ fontSize: 10, marginLeft: 8 }}>ADMIN</span> : null}
        {self ? <span className="dim m" style={{ fontSize: 10, marginLeft: 8 }}>YOU</span> : null}
      </td>
      <td className="l dim">{user.name ?? "—"}</td>
      <td className="m">{dateTime(user.created_at)}</td>
      <td className="m dim">{user.last_login_at ? timeAgo(user.last_login_at) : "never"}</td>
      <td className="m">{user.watchlist}</td>
      <td className="m">{user.holdings}</td>
      <td className="m" style={{ whiteSpace: "nowrap" }}>
        {self ? null : confirming ? (
          <span style={{ display: "inline-flex", gap: 6, alignItems: "center" }}>
            <span className="dim" style={{ fontSize: 11 }}>
              DELETE ACCOUNT AND ITS PORTFOLIO?
            </span>
            <button type="button" className="btn danger" disabled={busy} onClick={remove}>
              {busy ? "DELETING…" : "DELETE"}
            </button>
            <button type="button" className="btn" disabled={busy} onClick={() => setConfirming(false)}>
              KEEP
            </button>
          </span>
        ) : (
          <button type="button" className="btn" onClick={() => setConfirming(true)}>
            DELETE
          </button>
        )}
        {error ? <div className="dn" style={{ fontSize: 11, marginTop: 4 }}>{error}</div> : null}
      </td>
    </tr>
  );
}
