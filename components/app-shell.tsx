"use client";

import type { ReactNode } from "react";

type AppShellProps = {
  title: string;
  eyebrow: string;
  actions?: ReactNode;
  children: ReactNode;
};

export function AppShell({ title, eyebrow, actions, children }: AppShellProps) {
  const showHeader = Boolean(title || eyebrow || actions);

  return (
    <div className="appFrame">
      <main className="mainPane">
        {showHeader ? (
          <header className="topbar">
            <div>
              {eyebrow ? <p className="topbarEyebrow">{eyebrow}</p> : null}
              {title ? <h2 className="topbarTitle">{title}</h2> : null}
            </div>
            <div className="topbarActions">{actions}</div>
          </header>
        ) : null}
        <section className="contentPane">{children}</section>
      </main>
    </div>
  );
}
