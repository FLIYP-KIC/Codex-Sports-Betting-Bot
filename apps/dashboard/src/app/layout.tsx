import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "MLB Betting Bot Dashboard",
  description: "Local-first MLB model, automation, and recommendation tracking."
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}

