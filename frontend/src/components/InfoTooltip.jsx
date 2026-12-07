export default function InfoTooltip({
  text,
  label = "More information",
  align = "center",
  position = "bottom",
}) {
  return (
    <span
      className="tooltip-wrap"
      onClick={(e) => e.stopPropagation()}
    >
      <button
        type="button"
        className="tooltip-trigger"
        aria-label={label}
      >
        ⓘ
      </button>
      <span
        role="tooltip"
        className={`tooltip-bubble align-${align} pos-${position}`}
      >
        {text}
      </span>
    </span>
  );
}
