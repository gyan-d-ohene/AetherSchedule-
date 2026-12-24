import { initials as calcInitials } from "@/lib/utils";

export function Avatar({
  name, src, size = 36, className,
}: {
  name: string | null | undefined; src?: string | null; size?: number; className?: string;
}) {
  const style = { width: size, height: size };
  if (src) {
    return (
      <img
        src={src}
        alt={name || "avatar"}
        style={style}
        className={`rounded-full object-cover ${className || ""}`}
        onError={(e) => {
          (e.target as HTMLImageElement).style.display = "none";
        }}
      />
    );
  }
  return (
    <div
      style={{ ...style, fontSize: size * 0.38 }}
      className={`flex items-center justify-center rounded-full bg-primary/15 font-semibold text-primary ${className || ""}`}
    >
      {calcInitials(name)}
    </div>
  );
}
