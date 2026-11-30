import { rupees } from "../../lib/api";

export type TapItem = {
  item_id: string;
  labels: Record<string, string>;
  in_stock: boolean;
  unit_price_paise?: number;
};

export function itemName(item: TapItem): string {
  return item.labels["en-IN"] ?? Object.values(item.labels)[0] ?? "Menu item";
}

export default function TapFallbackMenu({
  items, message, onSelect,
}: {
  items: TapItem[];
  message: string;
  onSelect: (id: string) => void;
}) {
  return (
    <section aria-label="Tap menu" className="shop-menu">
      {message && <p role="status" className="inline-alert amber">{message}</p>}
      {items.length === 0 ? <p>No saved menu is available.</p> : (
        <ul className="menu-tiles">
          {items.map((item) => (
            <li key={item.item_id}>
              <button
                type="button"
                disabled={!item.in_stock}
                onClick={() => onSelect(item.item_id)}
                className="menu-tile"
              >
                <span className="menu-icon" aria-hidden="true">{/tea|chai|chaya|coffee|sulaimani/i.test(itemName(item)) ? "☕" : "◈"}</span>
                <span><strong>{itemName(item)}</strong>
                  {!item.in_stock ? <small>Sold out</small> : item.unit_price_paise != null && <small className="mono">{rupees(item.unit_price_paise)}</small>}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
