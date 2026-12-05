import { createContext, useContext } from "react";

/** The element pages portal their topbar actions into (null until mounted). */
export const TopbarSlotContext = createContext<HTMLElement | null>(null);

export const useTopbarSlot = () => useContext(TopbarSlotContext);
