// Vector version of the Verity logo, traced from the original artwork.

const BARS: [x: number, top: number, bottom: number][] = [
  [442, 243, 281], [461, 234, 291], [480, 219, 305], [499.5, 195, 329], [518.5, 219, 305], [537.5, 234, 291], [556.5, 243, 281],
];

/** The V with its tick and waveform. Set the height with a class. */
export function LogoMark({ className = 'h-9' }: { className?: string }) {
  return (
    <svg viewBox="238 178 448 348" className={className} aria-hidden="true">
      <path className="fill-[#B4B4B4]" d="M240 180H287L487 488L464 524Z" />
      <path className="fill-[#94CDAD]" d="M369 262H415.5L498.5 397.5L638 182H684L500.5 466Z" />
      {BARS.map(([x, top, bottom]) => (
        <path key={x} className="stroke-[#B4B4B4]" strokeWidth="9" strokeLinecap="round" d={`M${x} ${top + 4.5}V${bottom - 4.5}`} />
      ))}
    </svg>
  );
}

export function Wordmark({ className = 'h-4' }: { className?: string }) {
  return (
    <svg viewBox="259 576 408 71" className={`fill-[#737373] dark:fill-[#E3E8E5] ${className}`} role="img" aria-label="Verity">
      <path d="M259.5 576.7H274L293.3 632L312.3 576.7H327L302 646H284.7Z" />
      <path d="M350.2 576.7H390.8V588H364.3V605H387.8V616H364.3V634.7H390.8V646H350.2Z" />
      <path fillRule="evenodd" d="M418.2 576.7H445C460 576.7 470 585 470 598C470 607.5 464 614.5 454.5 617.5L470 646H454.2L439 619H432.2V646H418.2ZM432.2 588V608.5H443.5C451 608.5 455.3 604.8 455.3 598.2S451 588 443.5 588Z" />
      <path d="M496.7 576.7H510.8V646H496.7Z" />
      <path d="M535.5 576.7H586.3V588H568V646H554V588H535.5Z" />
      <path d="M606 576.7H620.7L636 608L651 576.7H666L642.9 621.5V646H629V621.7Z" />
    </svg>
  );
}