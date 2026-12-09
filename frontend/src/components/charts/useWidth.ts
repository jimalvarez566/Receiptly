import { useCallback, useState } from 'react'

/**
 * Track an element's width, so SVG charts draw at real pixel size.
 *
 * Returns a callback ref: it measures as soon as the element attaches (the
 * first ResizeObserver callback can arrive a frame later, or not at all in a
 * background tab), then follows resizes until the element detaches.
 */
export function useWidth<T extends HTMLElement>(): [(el: T | null) => (() => void) | undefined, number] {
  const [width, setWidth] = useState(0)
  const ref = useCallback((el: T | null) => {
    if (!el) return undefined
    setWidth(Math.floor(el.clientWidth))
    const observer = new ResizeObserver(([entry]) => setWidth(Math.floor(entry.contentRect.width)))
    observer.observe(el)
    return () => observer.disconnect()
  }, [])
  return [ref, width]
}
