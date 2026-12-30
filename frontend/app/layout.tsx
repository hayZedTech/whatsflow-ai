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
  title: "WhatsFlow AI | Multi-Tenant WhatsApp & Web Chatbox AI",
  description:
    "Multi-tenant WhatsApp & embeddable Web Chatbox AI platform with live catalog sync, product photo search, voice notes, order capture, and Paystack & Flutterwave checkout.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html
      lang="en"
      suppressHydrationWarning
      className={`${geistSans.variable} ${geistMono.variable} h-full antialiased`}
    >
      <head>
        <script
          dangerouslySetInnerHTML={{
            __html:
              "(function(){try{var t=localStorage.getItem('whatsflow_theme');if(t==='dark'||(!t&&window.matchMedia&&window.matchMedia('(prefers-color-scheme: dark)').matches)){document.documentElement.classList.add('dark');}else{document.documentElement.classList.remove('dark');}}catch(e){}})();",
          }}
        />
      </head>
      <body className="min-h-full flex flex-col">
        {children}
        <GlobalAlertHost />
      </body>
    </html>
  );
}
