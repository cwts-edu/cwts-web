import React, { useState } from "react";

export interface ArchiveIssueItem {
  issueId: string;
  issueNumber: number;
  periodLabel: string;
  coverImage: string;
  url: string;
}

export interface ArchiveYearGroup {
  year: number;
  issues: ArchiveIssueItem[];
}

export interface NewsletterArchiveProps {
  yearGroups: ArchiveYearGroup[];
}

export default function NewsletterArchive({
  yearGroups,
}: NewsletterArchiveProps) {
  const [activeYear, setActiveYear] = useState<number>(
    yearGroups[0]?.year ?? 0
  );

  if (yearGroups.length === 0) return null;

  const currentGroup =
    yearGroups.find((group) => group.year === activeYear) ?? yearGroups[0];

  return (
    <section className="not-prose mt-10">
      {/* Desktop: horizontal year tabs + 4-column grid */}
      <div className="hidden md:block">
        <div
          className="mb-5 flex flex-wrap items-baseline gap-6"
          role="tablist"
          aria-label="歷年院訊"
        >
          {yearGroups.map((group) => {
            const isActive = group.year === currentGroup.year;
            return (
              <button
                key={group.year}
                type="button"
                role="tab"
                aria-selected={isActive}
                onClick={() => setActiveYear(group.year)}
                className={`text-2xl transition ${
                  isActive
                    ? "font-bold text-darkviolet"
                    : "font-semibold text-lightpurple/60 hover:text-darkviolet"
                }`}
              >
                {group.year}
              </button>
            );
          })}
        </div>

        <div className="grid grid-cols-2 gap-6 sm:grid-cols-3 lg:grid-cols-4">
          {currentGroup.issues.map((issue) => (
            <a
              key={issue.issueId}
              href={issue.url}
              className="group block"
            >
              <div className="mb-2 text-base font-bold text-darkblue group-hover:text-darkviolet">
                {issue.periodLabel}
              </div>
              <div className="overflow-hidden rounded border border-gray-200 bg-white shadow-sm transition group-hover:shadow-md">
                <img
                  src={issue.coverImage}
                  alt={`${currentGroup.year} ${issue.periodLabel} 封面`}
                  className="aspect-[3/4] w-full object-cover"
                  loading="lazy"
                />
              </div>
            </a>
          ))}
        </div>
      </div>

      {/* Mobile: accordion year list + 2-column grid */}
      <div className="space-y-4 md:hidden">
        {yearGroups.map((group) => {
          const isOpen = group.year === activeYear;
          return (
            <div key={group.year}>
              <button
                type="button"
                aria-expanded={isOpen}
                onClick={() => setActiveYear(group.year)}
                className={`w-full text-left text-2xl transition ${
                  isOpen
                    ? "font-bold text-darkviolet"
                    : "font-semibold text-lightpurple/60 hover:text-darkviolet"
                }`}
              >
                {group.year}
              </button>
              {isOpen && (
                <div className="mt-3 grid grid-cols-2 gap-4">
                  {group.issues.map((issue) => (
                    <a
                      key={issue.issueId}
                      href={issue.url}
                      className="group block"
                    >
                      <div className="mb-1.5 text-sm font-bold text-darkblue group-hover:text-darkviolet">
                        {issue.periodLabel}
                      </div>
                      <div className="overflow-hidden rounded border border-gray-200 bg-white shadow-sm">
                        <img
                          src={issue.coverImage}
                          alt={`${group.year} ${issue.periodLabel} 封面`}
                          className="aspect-[3/4] w-full object-cover"
                          loading="lazy"
                        />
                      </div>
                    </a>
                  ))}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </section>
  );
}
