import React, { useState } from "react";

const SURGE_LOGO_URL = "/surge-logo.svg";

interface SurgeLogoProps {
  variant?: "dark" | "light";
  showProductLabel?: boolean;
  className?: string;
}

export const SurgeLogo: React.FC<SurgeLogoProps> = ({
  variant = "dark",
  showProductLabel = true,
  className = "",
}) => {
  const [imgFailed, setImgFailed] = useState(false);
  const isLight = variant === "light";

  return (
    <div className={`inline-flex items-center gap-3 select-none ${className}`}>
      {!imgFailed ? (
        <img
          src={SURGE_LOGO_URL}
          alt="Surge Global"
          className={`h-[22px] w-auto object-contain ${isLight ? "brightness-0 invert" : ""}`}
          onError={() => setImgFailed(true)}
        />
      ) : (
        <span
          className={`font-display text-[23px] font-extrabold tracking-tight leading-none ${
            isLight ? "text-white" : "text-[#171717]"
          }`}
        >
          surge<span className="text-[#E91D27]">.</span>
        </span>
      )}

      {showProductLabel && (
        <>
          <span
            className={`h-4 w-px ${isLight ? "bg-white/25" : "bg-neutral-200"}`}
            aria-hidden="true"
          />
          <span
            className={`text-xs font-medium tracking-tight ${
              isLight ? "text-white/80" : "text-neutral-500"
            }`}
          >
            Time &amp; Leave
          </span>
        </>
      )}
    </div>
  );
};
