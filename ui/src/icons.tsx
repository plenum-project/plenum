import { createElement } from "react";
import {
  ArrowLeftRight,
  ArrowUpDown,
  Baby,
  Bath,
  Box,
  Briefcase,
  Building2,
  ConciergeBell,
  DoorOpen,
  Dumbbell,
  Fan,
  FlaskConical,
  FolderTree,
  HeartPulse,
  Hospital,
  Layers,
  LayoutGrid,
  Lock,
  MapPin,
  Package,
  Pill,
  ScanLine,
  Server,
  Sofa,
  SprayCan,
  Stethoscope,
  Truck,
  Users,
  Utensils,
  Wrench,
  Zap,
  Cpu,
  CircleDot,
  Plug,
  type LucideIcon,
} from "lucide-react";

// One icon per location class. The REC class (Brick 1.4+'s location
// vocabulary) picks the icon; a class with no entry falls back to its
// tier — anything named *Room to the room icon, anything else to a box.
// Keyed by CURIE so a class is never confused with a tree depth: a site
// is a site whether it has buildings under it or not.

const BY_CLASS: Record<string, LucideIcon> = {
  // the tree
  "rec:Site": MapPin,
  "rec:Building": Building2,
  "rec:Hospital": Hospital,
  "rec:Level": Layers,
  "rec:Room": DoorOpen,
  // collections
  "rec:Portfolio": FolderTree,
  "rec:Campus": FolderTree,
  // clinical
  "rec:OperatingRoom": HeartPulse,
  "rec:TreatmentRoom": Stethoscope,
  "rec:TreatmentWaitingRoom": Sofa,
  "rec:RadiologyRoom": ScanLine,
  "rec:PharmacyRoom": Pill,
  "rec:Laboratory": FlaskConical,
  "rec:MothersRoom": Baby,
  // plant and infrastructure
  "rec:ClimateControlRoom": Fan,
  "rec:ElectricityRoom": Zap,
  "rec:DataServerRoom": Server,
  "rec:Workshop": Wrench,
  "rec:ServiceShaft": ArrowUpDown,
  "rec:ElevatorShaft": ArrowUpDown,
  "rec:Stairwell": ArrowUpDown,
  // circulation
  "rec:Hallway": ArrowLeftRight,
  "rec:Lobby": DoorOpen,
  "rec:Entrance": DoorOpen,
  "rec:Reception": ConciergeBell,
  // people
  "rec:Office": Briefcase,
  "rec:ConferenceRoom": Users,
  "rec:MultiPurposeRoom": LayoutGrid,
  "rec:Lounge": Sofa,
  "rec:RestingRoom": Sofa,
  "rec:ExerciseRoom": Dumbbell,
  "rec:LockerRoom": Lock,
  // support
  "rec:Storage": Package,
  "rec:LoadingReceivingRoom": Truck,
  "rec:Pantry": Utensils,
  "rec:CafeteriaRoom": Utensils,
  "rec:Toilet": Bath,
  "rec:Bathroom": Bath,
  "rec:CleaningRoom": SprayCan,
  // the live side
  "brick:Equipment": Cpu,
  "brick:Point": CircleDot,
  connection: Plug,
};

function iconFor(curie: string): LucideIcon {
  return BY_CLASS[curie] ?? (curie.endsWith("Room") ? DoorOpen : Box);
}

// Equipment and point subclasses (brick:VAV, brick:Zone_Air_Temperature_Sensor ...)
// fall back by kind, not by name.
export function kindIcon(kind: "location" | "equipment" | "point" | "connection", curie: string): LucideIcon {
  if (BY_CLASS[curie]) return BY_CLASS[curie];
  if (kind === "equipment") return Cpu;
  if (kind === "point") return CircleDot;
  if (kind === "connection") return Plug;
  return iconFor(curie);
}

export function ClassIcon({
  curie,
  size = 14,
  kind = "location",
}: {
  curie: string;
  size?: number;
  kind?: "location" | "equipment" | "point" | "connection";
}) {
  return createElement(kindIcon(kind, curie), {
    className: "ico",
    size,
    strokeWidth: 1.75,
    "aria-hidden": true,
  });
}
