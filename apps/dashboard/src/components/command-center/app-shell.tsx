"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  BarChart3,
  Bot,
  Brain,
  CalendarCheck,
  ClipboardList,
  Gauge,
  Globe2,
  Home,
  Landmark,
  ListChecks,
  Settings,
  ShieldCheck,
  WalletCards
} from "lucide-react";
import type { ReactNode } from "react";

const navItems = [
  { href: "/", label: "Dashboard", icon: Home },
  { href: "/today-card", label: "Today’s Card", icon: ClipboardList },
  { href: "/open-bets", label: "Open Bets", icon: ListChecks },
  { href: "/ledger", label: "Ledger", icon: Landmark },
  { href: "/performance", label: "Performance", icon: BarChart3 },
  { href: "/slate-performance", label: "Slate Quality", icon: Gauge },
  { href: "/model-audit", label: "Model Audit", icon: Brain },
  { href: "/market-review", label: "Market Review", icon: Globe2 },
  { href: "/automation", label: "Automation", icon: Bot },
  { href: "/settings", label: "Settings", icon: Settings }
];

export function AppShell({
  children,
  connectionStatus = "connected"
}: {
  children: ReactNode;
  connectionStatus?: "connected" | "missing_env" | "error";
}) {
  const pathname = usePathname();
  return (
    <div className="cc-shell">
      <aside className="cc-sidebar" aria-label="Main navigation">
        <Link className="cc-brand" href="/">
          <span className="cc-brandMark">
            <ShieldCheck size={25} strokeWidth={2.4} />
          </span>
          <span>
            <strong>SharpEdge</strong>
            <small>Command Center</small>
          </span>
        </Link>

        <nav className="cc-nav">
          {navItems.map((item) => {
            const active = isActive(pathname, item.href);
            const Icon = item.icon;
            return (
              <Link className={active ? "cc-navItem active" : "cc-navItem"} href={item.href} key={item.href}>
                <Icon size={18} strokeWidth={2.2} />
                <span>{item.label}</span>
              </Link>
            );
          })}
        </nav>

        <div className="cc-sidebarStatus">
          <span className={`cc-statusDot ${connectionStatus}`} />
          <strong>{connectionStatus === "connected" ? "Connected" : "Attention"}</strong>
          <small>
            {connectionStatus === "connected"
              ? "All systems operational"
              : connectionStatus === "missing_env"
                ? "DATABASE_URL missing"
                : "Database needs review"}
          </small>
          <div>
            <span>Agent Version</span>
            <b>v0.2.0</b>
          </div>
        </div>

        <div className="cc-userRail">
          <span className="cc-avatar">SB</span>
          <span>
            <strong>SharpEdge AI</strong>
            <small>Owner</small>
          </span>
        </div>
      </aside>
      <main className="cc-main">{children}</main>
    </div>
  );
}

function isActive(pathname: string, href: string) {
  if (href === "/") {
    return pathname === "/" || pathname === "/dashboard";
  }
  if (href === "/today-card") {
    return pathname === "/today-card" || pathname.startsWith("/cards/");
  }
  if (href === "/ledger") {
    return pathname === "/ledger" || pathname === "/bets" || pathname.startsWith("/bets/");
  }
  if (href === "/market-review") {
    return pathname === "/market-review" || pathname === "/polymarket";
  }
  return pathname === href || pathname.startsWith(`${href}/`);
}

export { CalendarCheck, Gauge, WalletCards };
