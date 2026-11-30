/** The attendees string as a list: names split on commas and new lines, as the backend counts them (contract section 3). */
export function attendeeNames(attendees: string): string[] {
  return attendees
    .split(/[,\n]/)
    .map((n) => n.trim())
    .filter(Boolean)
}

export const countPeople = (attendees: string): number => attendeeNames(attendees).length
