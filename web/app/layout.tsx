import type { Metadata } from "next";
import { FiltersProvider } from "@/components/filters";
import { Nav } from "@/components/nav";
import "./globals.css";

export const metadata: Metadata = {
  title: "LLM Observability",
  description: "Cost, latency, errors, traces and quality for Claude API calls",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body className="min-h-screen antialiased">
        <FiltersProvider>
          <Nav />
          <main className="mx-auto max-w-[1400px] px-5 py-6">{children}</main>
        </FiltersProvider>
      </body>
    </html>
  );
}
