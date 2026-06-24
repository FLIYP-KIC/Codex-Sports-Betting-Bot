import Link from "next/link";
import type { LucideIcon } from "lucide-react";
import type { ReactNode } from "react";

export function PageHeader({
  eyebrow = "Pages",
  title,
  description,
  actions
}: {
  eyebrow?: string;
  title: string;
  description?: string;
  actions?: ReactNode;
}) {
  return (
    <header className="cc-pageHeader">
      <div>
        <div className="cc-breadcrumb">{eyebrow} / <strong>{title}</strong></div>
        <h1>{title}</h1>
        {description ? <p>{description}</p> : null}
      </div>
      {actions ? <div className="cc-headerActions">{actions}</div> : null}
    </header>
  );
}

export function SectionCard({
  title,
  description,
  actions,
  children,
  className = ""
}: {
  title?: string;
  description?: string;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={`cc-card ${className}`}>
      {title || description || actions ? (
        <div className="cc-cardHeader">
          <div>
            {title ? <h2>{title}</h2> : null}
            {description ? <p>{description}</p> : null}
          </div>
          {actions ? <div className="cc-cardActions">{actions}</div> : null}
        </div>
      ) : null}
      {children}
    </section>
  );
}

export function MetricCard({
  label,
  value,
  detail,
  icon: Icon,
  tone = "neutral"
}: {
  label: string;
  value: string;
  detail?: string;
  icon?: LucideIcon;
  tone?: "neutral" | "positive" | "negative" | "warning" | "info";
}) {
  return (
    <div className={`cc-metric ${tone}`}>
      <div className="cc-metricIcon">{Icon ? <Icon size={19} strokeWidth={2.4} /> : null}</div>
      <span>{label}</span>
      <strong>{value}</strong>
      {detail ? <small>{detail}</small> : null}
    </div>
  );
}

export function StatusBadge({
  children,
  tone = "neutral"
}: {
  children: ReactNode;
  tone?: "neutral" | "positive" | "negative" | "warning" | "info" | "candidate" | "paper";
}) {
  return <span className={`cc-badge ${tone}`}>{children}</span>;
}

export function CommandLink({
  href,
  children,
  variant = "secondary"
}: {
  href: string;
  children: ReactNode;
  variant?: "primary" | "secondary" | "ghost";
}) {
  return (
    <Link className={`cc-button ${variant}`} href={href}>
      {children}
    </Link>
  );
}

export function EmptyState({ children }: { children: ReactNode }) {
  return <div className="cc-empty">{children}</div>;
}

export function Notice({ children, tone = "warning" }: { children: ReactNode; tone?: "warning" | "negative" | "info" }) {
  return <div className={`cc-notice ${tone}`}>{children}</div>;
}

export function StatStrip({
  items
}: {
  items: Array<{ label: string; value: string; tone?: "positive" | "negative" | "warning" | "neutral" }>;
}) {
  return (
    <div className="cc-statStrip">
      {items.map((item) => (
        <div className={item.tone ?? "neutral"} key={item.label}>
          <span>{item.label}</span>
          <strong>{item.value}</strong>
        </div>
      ))}
    </div>
  );
}
