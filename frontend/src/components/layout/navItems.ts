import { BarChart3, BriefcaseBusiness, FolderGit2, History, type LucideIcon } from "lucide-react";

export interface NavItem {
  path: string;
  label: string;
  icon: LucideIcon;
}

export const NAV_ITEMS: NavItem[] = [
  { path: "/analyze", label: "Analyze", icon: BarChart3 },
  { path: "/history", label: "History", icon: History },
  { path: "/jobs", label: "Jobs", icon: BriefcaseBusiness },
  { path: "/profile", label: "Profile", icon: FolderGit2 },
];
