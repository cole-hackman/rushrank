"use client";
import { TopbarWithLeftNav } from "@/components/TopbarWithLeftNav";
import { SubframeCore } from "@/components/SubframeCore";
import { DropdownMenu } from "@/components/DropdownMenu";
import { IconButton } from "@/ui/components/IconButton";
import { Avatar } from "@/ui/components/Avatar";
import { Download, User, Settings, LogOut, Shield, Tag, Users, BarChart3, ListChecks, ScrollText, GitMerge } from "lucide-react";
import { useRouter, usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { signOut } from "@/lib/auth";
import Protected from "@/components/Protected";
import ToastProvider from "@/components/ToastProvider";
import { ThemeProvider } from "@/components/ThemeProvider";
import { ThemeToggleItems } from "@/components/ThemeToggle";
import { ChapterThemeProvider } from "@/components/ChapterThemeProvider";
import Link from "next/link";
import { BottomNav } from "@/components/BottomNav";

const ROLE_CACHE_KEY = "rushapp_role";
const ROLE_CACHE_EXPIRY = 5 * 60 * 1000; // 5 minutes

type ManagingRole = "admin" | "exec" | null;

function getCachedRole(): ManagingRole | undefined {
  try {
    const cached = localStorage.getItem(ROLE_CACHE_KEY);
    if (!cached) return undefined;
    const { role, timestamp } = JSON.parse(cached);
    if (Date.now() - timestamp > ROLE_CACHE_EXPIRY) return undefined;
    return role === "admin" || role === "exec" ? role : null;
  } catch {
    return undefined;
  }
}

function setCachedRole(role: ManagingRole): void {
  try {
    localStorage.setItem(ROLE_CACHE_KEY, JSON.stringify({ role, timestamp: Date.now() }));
  } catch {
    // Ignore localStorage errors
  }
}

// The admin menu, on desktop and phone. Exec sees only what the server lets
// them use; their pages opt in with <AdminProtected allowExec>.
const ADMIN_LINKS = [
  { label: "Settings", href: "/settings", icon: Settings },
  { label: "Tag Management", href: "/admin/tags", icon: Tag },
  { label: "User Management", href: "/admin/users", icon: Users },
  { label: "Duplicates", href: "/admin/duplicates", icon: GitMerge },
  { label: "Bid List", href: "/bid-list", icon: ListChecks, exec: true },
  { label: "Activity Log", href: "/admin/audit", icon: ScrollText, exec: true },
  { label: "Analytics", href: "/analytics", icon: BarChart3 },
];

export default function DashboardLayout({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const [role, setRole] = useState<ManagingRole>(null);
  const isAdmin = role === "admin";
  const adminLinks = role ? ADMIN_LINKS.filter((link) => isAdmin || link.exec) : [];

  useEffect(() => {
    const cached = getCachedRole();
    if (cached !== undefined) {
      setRole(cached);
      return;
    }
    (async () => {
      try {
        const profile = await api<{ memberships: Array<{ role: string }> }>("/me", { timeout: 15000 });
        const roles = (profile.memberships || []).map((m) => String(m.role).toLowerCase());
        const found = roles.includes("admin") ? "admin" : roles.includes("exec") ? "exec" : null;
        setRole(found);
        setCachedRole(found);
      } catch (e: any) {
        // Not worth a toast: the menu is missing until the next page load.
        console.error("Failed to check role:", e);
      }
    })();
  }, []);

  const handleLogout = async () => {
    await signOut();
    window.location.href = "/login";
  };

  const getUserInitials = () => {
    if (typeof window === "undefined") return "U";
    const name = localStorage.getItem("user_name");
    const email = localStorage.getItem("user_email");
    const displayName = name || email?.split("@")[0] || "User";
    return displayName.slice(0, 2).toUpperCase();
  };

  const getUserImage = () => {
    // You can add user image URL from localStorage or API if available
    return null;
  };

  // Define mobile navigation items
  const mobileNavItems = [
    { label: "Home", href: "/dashboard" },
    { label: "Rush", href: "/rush" },
    { label: "Pipeline", href: "/pipeline" },
    { label: "PNMs", href: "/pnms" },
    { label: "Events", href: "/events" },
    { label: "Voting", href: "/voting" },
    { label: "Results", href: "/results" },
    ...adminLinks.map(({ label, href }) => ({ label, href })),
  ];

  return (
    <Protected>
      <ThemeProvider>
        <ChapterThemeProvider>
          <ToastProvider>
            <TopbarWithLeftNav
            mobileNavItems={mobileNavItems}
            leftSlot={
              <>
                <Link href="/dashboard" className="flex items-center justify-center touch:min-h-[44px] touch:min-w-[44px]">
                  <img
                    className="h-8 w-8 flex-none object-cover rounded-full"
                    src="/logo.png"
                    alt="RushRank"
                  />
                </Link>
                <div className="flex items-center gap-2">
                  <TopbarWithLeftNav.NavItem selected={pathname === "/dashboard"} href="/dashboard">
                    Home
                  </TopbarWithLeftNav.NavItem>
                  <TopbarWithLeftNav.NavItem selected={pathname === "/rush"} href="/rush">
                    Rush
                  </TopbarWithLeftNav.NavItem>
                  <TopbarWithLeftNav.NavItem selected={pathname === "/pipeline"} href="/pipeline">
                    Pipeline
                  </TopbarWithLeftNav.NavItem>
                  <TopbarWithLeftNav.NavItem selected={pathname === "/pnms"} href="/pnms">
                    PNMs
                  </TopbarWithLeftNav.NavItem>
                  <TopbarWithLeftNav.NavItem selected={pathname === "/voting"} href="/voting">
                    Voting
                  </TopbarWithLeftNav.NavItem>
                  <TopbarWithLeftNav.NavItem selected={pathname === "/results"} href="/results">
                    Results
                  </TopbarWithLeftNav.NavItem>
                  <TopbarWithLeftNav.NavItem selected={pathname === "/events"} href="/events">
                    Events
                  </TopbarWithLeftNav.NavItem>
                  {role && (
                    <SubframeCore.DropdownMenu.Root>
                      <SubframeCore.DropdownMenu.Trigger asChild>
                        <button
                          className={`flex items-center gap-1.5 px-3 py-2 text-sm font-medium rounded-lg transition-colors touch:min-h-[44px] ${adminLinks.some((link) => link.href === pathname)
                            ? "bg-primary/10 text-primary"
                            : "text-muted-foreground hover:bg-primary/5 hover:text-primary"
                            }`}
                        >
                          <Shield className="h-3.5 w-3.5" />
                          {isAdmin ? "Admin" : "Exec"}
                        </button>
                      </SubframeCore.DropdownMenu.Trigger>
                      <SubframeCore.DropdownMenu.Portal>
                        <SubframeCore.DropdownMenu.Content
                          side="bottom"
                          align="start"
                          sideOffset={4}
                        >
                          {adminLinks.map(({ label, href, icon: Icon }) => (
                            <DropdownMenu.DropdownItem
                              key={href}
                              icon={<Icon className="h-4 w-4" />}
                              onClick={() => router.push(href)}
                            >
                              {label}
                            </DropdownMenu.DropdownItem>
                          ))}
                        </SubframeCore.DropdownMenu.Content>
                      </SubframeCore.DropdownMenu.Portal>
                    </SubframeCore.DropdownMenu.Root>
                  )}
                </div>
              </>
            }
            rightSlot={
              <>
                <SubframeCore.DropdownMenu.Root>
                  <SubframeCore.DropdownMenu.Trigger asChild={true}>
                    {/* The 32px avatar sits in a 44px button so it is easy to
                        hit with a thumb. */}
                    <button
                      className="flex min-h-[44px] min-w-[44px] cursor-pointer items-center justify-center rounded-full"
                      aria-label="Account menu"
                    >
                      <Avatar image={getUserImage() || undefined}>
                        {getUserInitials()}
                      </Avatar>
                    </button>
                  </SubframeCore.DropdownMenu.Trigger>
                  <SubframeCore.DropdownMenu.Portal>
                    <SubframeCore.DropdownMenu.Content
                      side="bottom"
                      align="end"
                      sideOffset={4}
                    >
                      <DropdownMenu.DropdownItem
                        icon={<User className="h-4 w-4" />}
                        onClick={() => router.push("/profile")}
                      >
                        Profile
                      </DropdownMenu.DropdownItem>
                      {isAdmin && (
                        <DropdownMenu.DropdownItem
                          icon={<Settings className="h-4 w-4" />}
                          onClick={() => router.push("/settings")}
                        >
                          Settings
                        </DropdownMenu.DropdownItem>
                      )}
                      <SubframeCore.DropdownMenu.Separator />
                      <SubframeCore.DropdownMenu.Label className="px-2 py-1.5 text-xs font-medium text-neutral-500 dark:text-neutral-400">
                        Theme
                      </SubframeCore.DropdownMenu.Label>
                      <ThemeToggleItems />
                      <DropdownMenu.DropdownItem
                        icon={<Download className="h-4 w-4" />}
                        onClick={() => router.push("/exports")}
                      >
                        Export Center
                      </DropdownMenu.DropdownItem>
                      <SubframeCore.DropdownMenu.Separator />
                      <DropdownMenu.DropdownItem
                        icon={<LogOut className="h-4 w-4" />}
                        onClick={handleLogout}
                      >
                        Log out
                      </DropdownMenu.DropdownItem>
                    </SubframeCore.DropdownMenu.Content>
                  </SubframeCore.DropdownMenu.Portal>
                </SubframeCore.DropdownMenu.Root>
              </>
            }
          >
            <div className="w-full p-6 pb-24 md:pb-6">{children}</div>
          </TopbarWithLeftNav>
          <BottomNav />
            </ToastProvider>
          </ChapterThemeProvider>
        </ThemeProvider>
      </Protected>
  );
}
