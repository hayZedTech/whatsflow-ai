import type { Metadata } from "next";
import { Geist, Geist_Mono } from "next/font/google";
import { GlobalAlertHost } from "../components/AlertSystem";
import "./globals.css";

const geistSans = Geist({
  variable: "--font-geist-sans",
  subsets: ["latin"],
});

const geistMono = Geist_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  title: "WhatsFlow AI | WhatsApp Sales & Order Assistant",
  description: "Multi-tenant WhatsApp AI sales rep with Hybrid RAG catalog search, automatic order capture, and Paystack checkout.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html
      lang="en"
      className={`${geistSans.variable} ${geistMono.variable} h-full antialiased`}
    >
      <body className="min-h-full flex flex-col">
        {children}
        <GlobalAlertHost />
      </body>
    </html>
  );
}
