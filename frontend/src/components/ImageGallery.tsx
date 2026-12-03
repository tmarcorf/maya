import { useEffect, useRef, useState } from "react";

import type { ImageRef } from "../lib/images";

function ImageThumb({
  image,
  onOpen,
}: {
  image: ImageRef;
  onOpen: (image: ImageRef) => void;
}) {
  const [failed, setFailed] = useState(false);
  if (failed) return null;
  return (
    <button
      type="button"
      className="image-thumb"
      onClick={() => onOpen(image)}
      aria-label={`Ampliar imagem: ${image.alt}`}
    >
      <img
        src={image.src}
        alt={image.alt}
        loading="lazy"
        decoding="async"
        onError={() => setFailed(true)}
      />
    </button>
  );
}

export function ImageGallery({ images }: { images: ImageRef[] }) {
  const [active, setActive] = useState<ImageRef | null>(null);
  const closeRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!active) return;
    closeRef.current?.focus();
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      event.stopPropagation();
      setActive(null);
    };
    window.addEventListener("keydown", handleKeyDown, true);
    return () => window.removeEventListener("keydown", handleKeyDown, true);
  }, [active]);

  if (images.length === 0) return null;

  return (
    <>
      <div className="image-gallery">
        {images.map((image, index) => (
          <ImageThumb
            key={`${image.src}-${index}`}
            image={image}
            onOpen={setActive}
          />
        ))}
      </div>
      {active && (
        <div
          className="image-lightbox"
          data-image-lightbox="true"
          role="dialog"
          aria-modal="true"
          aria-label={active.alt}
          onClick={() => setActive(null)}
        >
          <div
            className="image-lightbox-body"
            onClick={(event) => event.stopPropagation()}
          >
            <img src={active.src} alt={active.alt} />
            <button
              ref={closeRef}
              type="button"
              className="image-lightbox-close"
              onClick={() => setActive(null)}
              aria-label="Fechar imagem"
            >
              ×
            </button>
          </div>
        </div>
      )}
    </>
  );
}
