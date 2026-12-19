import { LANGUAGES } from "../types/auth";

/** Checkbox group of supported languages, in a fixed order. */
export function LanguagePicker({
  legend,
  value,
  onChange,
  options = Object.keys(LANGUAGES),
}: {
  legend: string;
  value: string[];
  onChange(next: string[]): void;
  options?: string[];
}) {
  function toggle(code: string, checked: boolean) {
    onChange(checked ? [...value, code] : value.filter((c) => c !== code));
  }
  return (
    <fieldset>
      <legend className="text-sm font-medium text-slate-800">{legend}</legend>
      <div className="mt-2 grid grid-cols-3 gap-x-4 gap-y-1">
        {options.map((code) => (
          <label key={code} className="flex items-center gap-2 text-sm text-slate-700">
            <input
              type="checkbox"
              checked={value.includes(code)}
              onChange={(e) => toggle(code, e.target.checked)}
            />
            {LANGUAGES[code] ?? code}
          </label>
        ))}
      </div>
    </fieldset>
  );
}
