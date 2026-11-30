import type { TapItem } from "../components/TapFallbackMenu/TapFallbackMenu";

export type MenuCategory = { id: string; name: string };
export const UNCATEGORIZED = { id: "other", name: "Uncategorized" };

export type MenuItem = TapItem & {
  category?: string;
  aliases: string[];
  modifiers: string[];
  unit_price_paise: number;
  parcel_price_paise: number;
  tax_bps: number;
  active: boolean;
};

export type Catalog = { catalog_revision: number; shop_name: string; items: MenuItem[]; categories: MenuCategory[] };

export function groupMenu(items: MenuItem[], categories: MenuCategory[]) {
  const groups = new Map([...categories, UNCATEGORIZED].map((category) => [
    category.id, { ...category, items: [] as MenuItem[] },
  ]));
  const uncategorized = groups.get(UNCATEGORIZED.id)!;
  for (const item of items) {
    const group = groups.get(item.category ?? UNCATEGORIZED.id) ?? uncategorized;
    group.items.push(item);
  }
  return [...groups.values()].filter((group) => group.items.length > 0);
}
