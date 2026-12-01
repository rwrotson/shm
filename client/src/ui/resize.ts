// One ResizeObserver for every layout rule of the panel (whole-pixel columns, scales, titles, tabs,
// the log). Each observed element has its handlers; a handler registered for several elements (the
// tabs of one card) runs once per notification batch.
type Handler = (entry: ResizeObserverEntry) => void;

const handlers = new Map<Element, Handler[]>();
const observer = new ResizeObserver((entries) => {
  const ran = new Set<Handler>();
  for (const entry of entries) {
    for (const handler of handlers.get(entry.target) ?? []) {
      if (ran.has(handler)) continue;
      ran.add(handler);
      handler(entry);
    }
  }
});

export function onResize(element: Element, handler: Handler): void {
  const list = handlers.get(element);
  if (list) list.push(handler);
  else handlers.set(element, [handler]);
  observer.observe(element);
}

export function stopResizeWithin(parent: Element): void {
  for (const element of handlers.keys()) {
    if (element === parent || !parent.contains(element)) continue;
    observer.unobserve(element);
    handlers.delete(element);
  }
}

// Runs an element's handlers again on the next notification (observing anew always notifies once).
export function relayout(element: Element): void {
  observer.unobserve(element);
  observer.observe(element);
}
