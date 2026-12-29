'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import { addDays, addMonths, eachDayOfInterval, endOfMonth, format, isSameMonth, startOfMonth, subDays } from 'date-fns';
import { fr } from 'date-fns/locale';
import { ArrowLeft, ChevronLeft, ChevronRight, Globe, Loader2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { cn } from '@/lib/utils';
import { allTimezones, dayIn, longDayIn, placeName, timeIn, timezoneLabel } from './timezone';

export interface Slot { startsAt: string; endsAt: string; }

interface Props {
  slotsUrl: string;
  ownerTimezone: string;
  timezone: string;
  onTimezoneChange: (timezone: string) => void;
  confirming: boolean;
  /** Change après un refus : le mois est rechargé, le créneau pris disparaît. */
  version: number;
  onConfirm: (slot: Slot) => void;
}

const isoDay = (date: Date) => format(date, 'yyyy-MM-dd');
const dayLabel = (day: string) => longDayIn(`${day}T12:00:00Z`, 'UTC');

export function SlotPicker({ slotsUrl, ownerTimezone, timezone, onTimezoneChange, confirming, version, onConfirm }: Props) {
  const [month, setMonth] = useState(() => startOfMonth(new Date()));
  const [attempt, setAttempt] = useState(0);
  const [loaded, setLoaded] = useState<{ key: string; slots: Slot[] | null } | null>(null);
  const [day, setDay] = useState<string | null>(null);
  const [selectedAt, setSelectedAt] = useState<string | null>(null);
  const firstLoad = useRef(true);
  const heading = useRef<HTMLHeadingElement>(null);

  // Un jour de marge de chaque côté : le 1er ici peut être la veille chez le propriétaire.
  const url = `${slotsUrl}&date=${isoDay(subDays(month, 1))}&to=${isoDay(addDays(endOfMonth(month), 1))}`;
  const key = `${url}#${version}.${attempt}`;
  const loading = loaded?.key !== key;
  const failed = !loading && !loaded?.slots;

  useEffect(() => {
    const controller = new AbortController();
    fetch(url, { signal: controller.signal })
      .then(async (res) => {
        if (!res.ok) throw new Error(String(res.status));
        const slots: Slot[] = (await res.json()).slots;
        // En fin de mois tout peut être passé : on ouvre alors sur le mois suivant.
        const nothingLeft = !slots.some((s) => dayIn(s.startsAt, timezone).startsWith(format(month, 'yyyy-MM')));
        if (firstLoad.current && nothingLeft) setMonth(addMonths(month, 1));
        firstLoad.current = false;
        setLoaded({ key, slots });
      })
      .catch(() => { if (!controller.signal.aborted) setLoaded({ key, slots: null }); });
    return () => controller.abort();
    // Changer de fuseau regroupe les créneaux autrement, sans les recharger.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  const byDay = useMemo(() => {
    const days = new Map<string, Slot[]>();
    for (const slot of (!loading && loaded?.slots) || []) {
      const slotDay = dayIn(slot.startsAt, timezone);
      days.set(slotDay, [...(days.get(slotDay) ?? []), slot]);
    }
    return days;
  }, [loading, loaded, timezone]);

  // Chaque changement d'écran se lit depuis son titre
  useEffect(() => { heading.current?.focus({ preventScroll: true }); }, [day]);

  const timezonePicker = (
    <label className="relative flex min-h-11 items-center gap-2 rounded-md border px-3 text-sm focus-within:ring-2 focus-within:ring-ring">
      <Globe className="size-4 shrink-0 text-muted-foreground" />
      <span className="min-w-0 flex-1 truncate">Heure de <strong className="font-semibold">{timezoneLabel(timezone)}</strong></span>
      <span className="shrink-0 text-muted-foreground underline underline-offset-2">Changer</span>
      <select
        aria-label="Fuseau horaire"
        value={timezone}
        disabled={confirming}
        onChange={(e) => onTimezoneChange(e.target.value)}
        className="absolute inset-0 w-full cursor-pointer text-base opacity-0"
      >
        {allTimezones(timezone).map((tz) => <option key={tz} value={tz}>{timezoneLabel(tz)}</option>)}
      </select>
    </label>
  );

  const retry = (
    <div className="space-y-3 py-6 text-center">
      <p className="text-sm text-muted-foreground">Impossible de charger les créneaux.</p>
      <Button variant="outline" onClick={() => setAttempt((n) => n + 1)}>Réessayer</Button>
    </div>
  );

  if (day) {
    const slots = byDay.get(day) ?? [];
    const selected = slots.find((s) => s.startsAt === selectedAt);
    return (
      <div key="horaires" className="animate-in fade-in slide-in-from-right-4 space-y-4 duration-200 motion-reduce:animate-none">
        <div className="flex items-center gap-1">
          <Button
            variant="ghost" className="-ml-2 size-11" aria-label="Revenir au calendrier" disabled={confirming}
            onClick={() => { setDay(null); setSelectedAt(null); }}
          >
            <ArrowLeft className="size-5" />
          </Button>
          <h2 ref={heading} tabIndex={-1} className="text-lg font-semibold outline-none first-letter:uppercase">{dayLabel(day)}</h2>
        </div>
        {timezonePicker}
        {loading && (
          <div className="grid grid-cols-3 gap-2">{Array.from({ length: 9 }, (_, i) => <Skeleton key={i} className="h-11" />)}</div>
        )}
        {failed && retry}
        {!loading && !failed && !slots.length && (
          <p className="text-sm text-muted-foreground">Plus d’horaire libre ce jour-là. Revenez au calendrier pour en choisir un autre.</p>
        )}
        {slots.length > 0 && (
          <div className="grid grid-cols-3 gap-2 md:grid-cols-4">
            {slots.map((slot) => (
              <button
                key={slot.startsAt}
                type="button"
                aria-pressed={slot === selected}
                disabled={confirming}
                onClick={() => setSelectedAt(slot.startsAt)}
                className={cn(
                  'min-h-11 rounded-md border text-base tabular-nums transition-colors',
                  slot === selected ? 'border-primary bg-primary text-primary-foreground' : 'hover:bg-muted',
                )}
              >
                {timeIn(slot.startsAt, timezone)}
              </button>
            ))}
          </div>
        )}
        {selected && (
          <div className="sticky bottom-0 space-y-2 border-t bg-card py-3">
            {timeIn(selected.startsAt, timezone) !== timeIn(selected.startsAt, ownerTimezone) && (
              <p className="text-center text-sm text-muted-foreground">
                Soit {timeIn(selected.startsAt, ownerTimezone)} pour votre interlocuteur ({placeName(ownerTimezone)})
              </p>
            )}
            <Button className="h-12 w-full text-base" disabled={confirming} onClick={() => onConfirm(selected)}>
              {confirming
                ? <><Loader2 className="size-4 animate-spin" /> Réservation en cours…</>
                : `Réserver à ${timeIn(selected.startsAt, timezone)}`}
            </Button>
          </div>
        )}
      </div>
    );
  }

  return (
    <div key="jours" className="animate-in fade-in space-y-3 duration-200 motion-reduce:animate-none">
      <h2 ref={heading} tabIndex={-1} className="text-lg font-semibold outline-none">Choisissez un jour</h2>
      {timezonePicker}
      <div className="flex items-center justify-between">
        <Button
          variant="ghost" className="size-11" aria-label="Mois précédent"
          disabled={isSameMonth(month, new Date())} onClick={() => setMonth(addMonths(month, -1))}
        >
          <ChevronLeft className="size-5" />
        </Button>
        <p aria-live="polite" className="font-medium first-letter:uppercase">{format(month, 'MMMM yyyy', { locale: fr })}</p>
        <Button variant="ghost" className="size-11" aria-label="Mois suivant" onClick={() => setMonth(addMonths(month, 1))}>
          <ChevronRight className="size-5" />
        </Button>
      </div>
      {failed ? retry : (
        <div aria-busy={loading} className={cn('grid grid-cols-7 gap-1 text-center', loading && 'animate-pulse')}>
          {['Lu', 'Ma', 'Me', 'Je', 'Ve', 'Sa', 'Di'].map((d) => (
            <div key={d} className="py-1 text-xs font-medium text-muted-foreground">{d}</div>
          ))}
          {Array.from({ length: (month.getDay() + 6) % 7 }, (_, i) => <div key={`vide-${i}`} />)}
          {eachDayOfInterval({ start: month, end: endOfMonth(month) }).map((date) => {
            const value = isoDay(date);
            const free = byDay.has(value);
            return (
              <button
                key={value}
                type="button"
                disabled={!free}
                aria-label={dayLabel(value)}
                onClick={() => setDay(value)}
                className={cn(
                  'h-11 rounded-md text-base tabular-nums transition-colors',
                  free
                    ? 'bg-primary/10 font-semibold text-primary hover:bg-primary hover:text-primary-foreground'
                    : 'text-muted-foreground/50',
                )}
              >
                {format(date, 'd')}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
