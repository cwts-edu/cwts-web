import React, { useState, useEffect, useRef } from "react";

export interface TocItem {
  slug: string;
  title: string;
  subtitle?: string;
  url: string;
}

export interface MobileTocDrawerProps {
  issueLabel: string;
  currentSlug: string;
  items: TocItem[];
  pdfUrl: string;
}

export default function MobileTocDrawer({
  issueLabel,
  currentSlug,
  items,
  pdfUrl,
}: MobileTocDrawerProps) {
  const [open, setOpen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const closeBtnRef = useRef<HTMLButtonElement>(null);
  const wasOpenRef = useRef(false);

  useEffect(() => {
    if (open) {
      wasOpenRef.current = true;
      const prevOverflow = document.body.style.overflow;
      document.body.style.overflow = "hidden";
      closeBtnRef.current?.focus();

      const onKeyDown = (event: KeyboardEvent) => {
        if (event.key === "Escape") setOpen(false);
      };
      window.addEventListener("keydown", onKeyDown);

      return () => {
        document.body.style.overflow = prevOverflow;
        window.removeEventListener("keydown", onKeyDown);
      };
    }

    if (wasOpenRef.current) {
      wasOpenRef.current = false;
      triggerRef.current?.focus();
    }
  }, [open]);

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        onClick={() => setOpen(true)}
        aria-label="展開本期目錄"
        aria-haspopup="dialog"
        aria-controls="mobile-toc-dialog"
        aria-expanded={open}
        className="inline-flex items-center justify-center rounded-md p-2 text-darkviolet hover:bg-maxpurple/10 lg:hidden"
      >
        <svg
          className="h-6 w-6"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2.5"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
        >
          <line x1="3" y1="6" x2="21" y2="6" />
          <line x1="3" y1="12" x2="21" y2="12" />
          <line x1="3" y1="18" x2="21" y2="18" />
        </svg>
      </button>

      {open && (
        <div
          id="mobile-toc-dialog"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-6 backdrop-blur-sm lg:hidden"
          onClick={() => setOpen(false)}
          role="dialog"
          aria-modal="true"
          aria-label={`${issueLabel} 目錄`}
        >
          <div
            className="max-h-[80vh] w-full max-w-md overflow-y-auto rounded-xl bg-white p-6 shadow-2xl"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="mb-4 flex items-center justify-between border-b border-gray-200 pb-3">
              <div className="text-lg font-bold text-darkviolet">
                {issueLabel} 目錄
              </div>
              <button
                ref={closeBtnRef}
                type="button"
                onClick={() => setOpen(false)}
                aria-label="關閉目錄"
                className="rounded-md p-1 text-gray-500 hover:bg-gray-100 hover:text-darkviolet"
              >
                <svg
                  className="h-5 w-5"
                  viewBox="0 0 20 20"
                  fill="currentColor"
                  aria-hidden="true"
                >
                  <path d="M6.28 5.22a.75.75 0 0 0-1.06 1.06L8.94 10l-3.72 3.72a.75.75 0 1 0 1.06 1.06L10 11.06l3.72 3.72a.75.75 0 1 0 1.06-1.06L11.06 10l3.72-3.72a.75.75 0 0 0-1.06-1.06L10 8.94 6.28 5.22Z" />
                </svg>
              </button>
            </div>

            <nav className="space-y-3" aria-label="本期文章目錄">
              {items.map((item) => {
                const isCurrent = item.slug === currentSlug;
                return (
                  <a
                    key={item.slug}
                    href={item.url}
                    aria-current={isCurrent ? "page" : undefined}
                    onClick={() => setOpen(false)}
                    className={`block text-base leading-snug transition ${
                      isCurrent
                        ? "font-bold text-darkviolet"
                        : "text-gray-700 hover:text-darkviolet"
                    }`}
                  >
                    <div>{item.title}</div>
                    {item.subtitle && (
                      <div className="mt-0.5 text-sm font-normal text-gray-500">
                        {item.subtitle}
                      </div>
                    )}
                  </a>
                );
              })}
            </nav>

            <div className="mt-6 border-t border-gray-200 pt-4">
              <a
                href={pdfUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1.5 text-sm font-semibold text-maxpurple hover:text-darkviolet"
              >
                下載本期 PDF ↗
              </a>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
