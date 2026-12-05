const icon = (body) =>
  `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;

const ribbon = "M7 4.5h10a1 1 0 0 1 1 1V20l-6-3.6L6 20V5.5a1 1 0 0 1 1-1Z";

export const Icons = {
  account: icon('<circle cx="12" cy="8" r="3.5"/><path d="M4.8 20c.3-4.3 2.9-6.4 7.2-6.4s7 2.1 7.2 6.4"/>'),
  book: icon('<path d="M3 5.6c3.1-.7 6.5-.1 9 1.5 2.5-1.6 5.9-2.2 9-1.5v12.8c-3.3-.5-6.2.1-9 1.8-2.8-1.7-5.7-2.3-9-1.8z"/><path d="M12 7.3v12M6.2 9.8l2.5.7"/>'),
  shelf: icon('<rect x="3.5" y="5" width="4.5" height="14" rx="1.2"/><path d="M10.8 5.5v13M14 6.8l3.8-1 3.1 12.6-3.8 1zM3.6 15.6h4.2"/>'),
  history: icon('<path d="M4.2 9a8 8 0 1 1-.2 5.5M3.2 5.3v4.5h4.5M12.4 8v4.3l3 1.7"/>'),
  search: icon('<circle cx="10.3" cy="10.3" r="6.3"/><path d="m15 15 4.6 4.6" stroke-width="2.3"/>'),
  settings: icon('<path d="M4 7.5h8m4.5 0H20M4 16.5h3.5m4.5 0h8"/><circle cx="14.2" cy="7.5" r="2.3"/><circle cx="9.8" cy="16.5" r="2.3"/>'),
  moon: icon('<path d="M19.6 14.3A8 8 0 0 1 9.4 4a8 8 0 1 0 10.2 10.3Z"/><path d="M17.5 3.8v3.4m-1.7-1.7h3.4"/>'),
  sun: icon('<circle cx="12" cy="12" r="3.7"/><path d="M12 2.8v2m0 14.4v2M2.8 12h2m14.4 0h2M5.5 5.5l1.4 1.4m10.2 10.2 1.4 1.4M18.5 5.5l-1.4 1.4M6.9 17.1l-1.4 1.4"/>'),
  close: icon('<path d="m7.3 7.3 9.4 9.4m0-9.4-9.4 9.4" stroke-width="2"/>'),
  arrowLeft: icon('<path d="M19.3 12H4.7m6.2-6.2L4.7 12l6.2 6.2"/>'),
  chevronLeft: icon('<path d="m14.4 6-5.6 6 5.6 6" stroke-width="2"/>'),
  chevronRight: icon('<path d="m9.6 6 5.6 6-5.6 6" stroke-width="2"/>'),
  bookmark: icon(`<path d="${ribbon}"/><path d="M9.3 7.7h5.4"/>`),
  bookmarkFilled: icon(`<path d="${ribbon}" fill="currentColor"/>`),
};
