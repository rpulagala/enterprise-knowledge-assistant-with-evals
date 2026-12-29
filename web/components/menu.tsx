"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useRef } from "react";
import type { Role } from "@/lib/api/types";
import { GROUPS } from "@/lib/screens";

export function Menu({ role }: { role: Role | null }) {
  const path = usePathname();
  const bar = useRef<HTMLElement>(null);
  useEffect(() => {
    // On a phone the menu is a strip. Bring the current screen into its middle without moving the page.
    const strip = bar.current;
    const current = strip?.querySelector<HTMLElement>("[aria-current]");
    if (!strip || !current || strip.scrollWidth <= strip.clientWidth) return;
    const [outer, inner] = [strip.getBoundingClientRect(), current.getBoundingClientRect()];
    strip.scrollLeft += inner.left - outer.left - (outer.width - inner.width) / 2;
  }, [path]);
  return (
    <nav className="menu" aria-label="Screens" ref={bar}>
      <b>Fernhollow Knowledge Assistant</b>
      {GROUPS.filter((group) => role && (group.roles as readonly Role[]).includes(role)).map((group) => (
        <div key={group.name}>
          <span id={`menu-${group.name}`}>{group.name}</span>
          <ul aria-labelledby={`menu-${group.name}`}>
            {group.screens.map(([href, name]) => (
              <li key={href}>
                <Link href={href} prefetch={false} aria-current={path === href || path.startsWith(`${href}/`) ? "page" : undefined}>
                  {name}
                </Link>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </nav>
  );
}
