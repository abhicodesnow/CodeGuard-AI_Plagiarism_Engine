import type { Metadata } from "next";
import "./globals.css";
import ApolloWrapper from "../components/ApolloWrapper";
import RequireAuth from "../components/RequireAuth";

export const metadata: Metadata = {
  title: "CodeGuard | Code Forensics",
  description: "Structural Plagiarism Engine",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en">
      <body className="bg-black text-zinc-100 antialiased">
        <ApolloWrapper>
          <RequireAuth>{children}</RequireAuth>
        </ApolloWrapper>
      </body>
    </html>
  );
}