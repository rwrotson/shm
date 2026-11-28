// The connection status at the right of the page header.
import { on } from "../state/events.ts";

export function createConnection(element: HTMLElement): void {
  const text = element.querySelector<HTMLElement>("span:last-child")!;
  on("connection", ({ text: status, connected }) => {
    element.classList.toggle("connected", connected);
    text.textContent = status;
  });
}
