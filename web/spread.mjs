// Pure spread grouping. Pages are 0-based here; progress is stored 1-based.

export function buildUnits(total, coverAlone = true) {
  const units = [];
  const n = Math.max(0, Number(total) || 0);
  let i = 0;
  if (coverAlone && n > 0) {
    units.push([0]);
    i = 1;
  }
  while (i < n) {
    units.push(i + 1 < n ? [i, i + 1] : [i]);
    i += 2;
  }
  return units;
}

export function unitIndexForPage(units, page) {
  if (!units.length) return 0;
  const index = units.findIndex((unit) => unit.includes(page));
  return index >= 0 ? index : units.length - 1;
}

/** Visual left-to-right order of the pages in a unit. */
export function visualPages(unit, direction = "ltr", swap = false) {
  const reversed = (direction === "rtl") !== Boolean(swap);
  return reversed ? [...unit].reverse() : [...unit];
}

/** Which column a lone page sits in. In RTL it hugs the right (binding) side. */
export function singleSide(direction = "ltr", swap = false) {
  const reversed = (direction === "rtl") !== Boolean(swap);
  return reversed ? "right" : "left";
}
