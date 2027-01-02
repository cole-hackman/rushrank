"use client";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { api } from "@/lib/api";
import { useToast } from "@/components/ToastProvider";

/**
 * AdminProtected - Route protection for admin-only pages
 * Checks /api/me for admin role in any membership. `allowExec` also lets exec
 * in; use it only where the server does, or the page opens and then fails.
 * Redirects non-admins with toast message
 */
export default function AdminProtected({ children, allowExec = false }: { children: React.ReactNode; allowExec?: boolean }) {
  const router = useRouter();
  const { toast } = useToast();
  const [ready, setReady] = useState(false);
  const [isAdmin, setIsAdmin] = useState(false);

  useEffect(() => {
    (async () => {
      try {
        const profile = await api<{ memberships: Array<{ role: string }> }>("/me");
        const hasAdminRole = profile.memberships?.some(
          (m) => ["admin", ...(allowExec ? ["exec"] : [])].includes(String(m.role).toLowerCase()),
        );
        setIsAdmin(hasAdminRole);
        if (!hasAdminRole) {
          toast({ title: "Access Denied", description: allowExec ? "Admin or exec access required" : "Admin access required" });
          router.replace("/dashboard");
        }
      } catch (e: any) {
        console.error("Failed to check admin status:", e);
        toast({ title: "Access Denied", description: "Unable to verify admin status" });
        router.replace("/dashboard");
      } finally {
        setReady(true);
      }
    })();
  }, [router, toast, allowExec]);

  if (!ready) {
    return (
      <div className="flex h-screen items-center justify-center">
        <div className="text-beta-gray">Checking permissions...</div>
      </div>
    );
  }

  if (!isAdmin) {
    return null; // Will redirect
  }

  return <>{children}</>;
}

