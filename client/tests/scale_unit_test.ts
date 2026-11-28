// Unit tests for web/core/scale.ts: zone boundaries and gap-centred ticks for any number of zones.
import { assert, assertEquals } from "./assert.ts";
import { gapTickLefts, SCALE_BAR_GAP, SCALE_BAR_SIZE, SCALE_PITCH, trackWidth, zoneBoundaries, zoneCenter, zoneIndexAt, zoneSegments } from "../src/core/scale.ts";

const MAX = 127;

Deno.test("zone boundaries are the first position of each next zone", () => {
  for (let count = 2; count <= 30; count++) {
    const boundaries = zoneBoundaries(count, MAX);
    assertEquals(boundaries.length, count - 1, `${count} zones`);
    boundaries.forEach((boundary, i) => {
      assertEquals(zoneIndexAt(boundary, count, MAX), i + 1, `${count} zones: boundary ${boundary}`);
      assertEquals(zoneIndexAt(boundary - 1, count, MAX), i, `${count} zones: before boundary ${boundary}`);
    });
    assertEquals([zoneIndexAt(0, count, MAX), zoneIndexAt(MAX, count, MAX)], [0, count - 1], `${count} zones: ends`);
  }
});

Deno.test("zone ticks sit in the middle pixel of distinct gaps, in order, near their boundary", () => {
  for (let count = 2; count <= 30; count++) {
    const boundaries = zoneBoundaries(count, MAX);
    for (let bars = count; bars <= 80; bars++) {
      const lefts = gapTickLefts(boundaries, bars, MAX);
      const name = `${count} zones on ${bars} bars`;
      assertEquals(lefts.length, boundaries.length, name);
      lefts.forEach((left, i) => {
        // Gap k spans [k·pitch − 3, k·pitch); its middle pixel is k·pitch − 2.
        const gap = (left + SCALE_BAR_GAP - 1) / SCALE_PITCH;
        assert(Number.isInteger(gap) && gap >= 1 && gap <= bars - 1, `${name}: tick ${i} at ${left}px is not in a gap middle`);
        if (i > 0) assert(left > lefts[i - 1], `${name}: ticks ${i - 1} and ${i} share a gap or are out of order`);
      });
      // With room to spare, every tick is the nearest gap to its boundary on the fill.
      if (bars >= 3 * count) {
        lefts.forEach((left, i) => {
          const exact = boundaries[i] / MAX * trackWidth(bars);
          assert(Math.abs(left + 0.5 - exact) <= SCALE_PITCH / 2 + 1, `${name}: tick ${i} at ${left}px is far from ${exact.toFixed(1)}px`);
        });
      }
    }
  }
});

Deno.test("too many zones for the scale are rejected", () => {
  let error = "";
  try {
    gapTickLefts(zoneBoundaries(10, MAX), 9, MAX);
  } catch (caught) {
    error = (caught as Error).message;
  }
  assertEquals(error, "9 zone ticks need 9 gaps; a 9-bar scale has 8");
});

Deno.test("zone centres fall inside their zones", () => {
  for (let count = 1; count <= 30; count++) {
    for (let i = 0; i < count; i++) assertEquals(zoneIndexAt(zoneCenter(i, count, MAX), count, MAX), i, `${count} zones: centre of ${i}`);
  }
});

Deno.test("zone segments tile the track bar by bar, split at the gap ticks", () => {
  for (let count = 1; count <= 12; count++) {
    for (let bars = count; bars <= 80; bars++) {
      const name = `${count} zones on ${bars} bars`;
      const segments = zoneSegments(count, bars, MAX);
      const ticks = gapTickLefts(zoneBoundaries(count, MAX), bars, MAX);
      assertEquals(segments.length, count, name);
      assertEquals([segments[0].start, segments.at(-1)!.end], [0, trackWidth(bars)], `${name}: ends`);
      segments.forEach(({ start, end }, i) => {
        assert(start % SCALE_PITCH === 0 && (end + SCALE_BAR_GAP) % SCALE_PITCH === 0, `${name}: zone ${i} [${start}, ${end}) is not whole bars`);
        assert(end - start >= SCALE_BAR_SIZE, `${name}: zone ${i} has no bar`);
        if (i > 0) {
          // The gap between two zones is exactly the gap holding their tick.
          assertEquals([segments[i - 1].end, start], [ticks[i - 1] - 1, ticks[i - 1] + 2], `${name}: split ${i}`);
        }
      });
    }
  }
});

Deno.test("the CSS bar tokens match the scale geometry", async () => {
  const tokens = await Deno.readTextFile(new URL("../src/styles/tokens.css", import.meta.url));
  const px = (name: string) => Number(tokens.match(new RegExp(`--${name}: (\\d+)px;`))?.[1]);
  assertEquals(px("bar"), SCALE_BAR_SIZE, "--bar");
  assertEquals(px("bar-gap"), SCALE_BAR_GAP, "--bar-gap");
});
