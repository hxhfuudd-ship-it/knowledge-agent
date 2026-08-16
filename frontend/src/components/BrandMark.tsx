export function BrandMark({ size = "md" }: { size?: "sm" | "md" }) {
  return (
    <span className={`brand-mark brand-mark--${size}`} aria-hidden="true">
      <svg viewBox="0 0 280 280" fill="none" role="presentation">
        <path
          d="M42 59 C57 56 70 65 77 83 L114 175 C121 193 144 194 152 175 L193 74 C200 56 219 51 232 61 C241 70 243 85 236 100 L197 201 C188 222 169 233 145 232"
          stroke="currentColor"
          strokeWidth="25"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
    </span>
  );
}
