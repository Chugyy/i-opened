'use client';

import { use, useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { CalendarCheck, CheckCircle2, Clock, Loader2 } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Skeleton } from '@/components/ui/skeleton';
import { cn } from '@/lib/utils';
import { SlotPicker, type Slot } from './SlotPicker';
import { deviceTimezone, longDayIn, timeIn, timezoneLabel } from './timezone';

const API = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000';

// Durée de l'écran « c'est noté » entre les coordonnées et le calendrier
const VALIDATED_MS = 1200;

interface PublicCalendar {
  calendarId: string;
  name: string;
  description?: string;
  slotDuration: number;
  timezone: string;
  questions: Question[];
}

interface Question {
  id: string;
  label: string;
  type: string;
  options?: string[];
  required: boolean;
}

interface QualifyResponse { leadId: string; qualified: boolean; }

const CONTACT_FIELDS = [
  { name: 'first_name', label: 'Prénom', type: 'text', autoComplete: 'given-name', half: true },
  { name: 'last_name', label: 'Nom', type: 'text', autoComplete: 'family-name', half: true },
  { name: 'email', label: 'Email', type: 'email', autoComplete: 'email', half: false },
  { name: 'phone', label: 'Téléphone', type: 'tel', autoComplete: 'tel', half: false },
] as const;

// Affichée dans la fenêtre d'un autre site : ni marges ni logo, la place va au rendez-vous.
const noSubscription = () => () => {};
function useEmbedded(): boolean {
  return useSyncExternalStore(noSubscription, () => window.self !== window.top, () => false);
}

// Dit quel champ corriger quand le serveur refuse le formulaire
async function submitErrorMessage(res: Response): Promise<string> {
  const body = await res.json().catch(() => null);
  const fields: string[] = Array.isArray(body?.detail) ? body.detail.map((d: { loc?: string[] }) => d.loc?.[1]) : [];
  if (fields.includes('phone')) return 'Numéro de téléphone invalide. Exemple : 06 12 34 56 78 ou +33 6 12 34 56 78.';
  if (fields.includes('email')) return 'Adresse e-mail invalide.';
  return 'Erreur lors de la soumission. Réessayez dans un instant.';
}

// ─── Main Page ────────────────────────────────────────────────────────────────

export default function BookingPage({ params, searchParams }: { params: Promise<{ slug: string }>; searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const { slug } = use(params);
  const sp = use(searchParams);
  const trackingParams = {
    source: typeof sp.source === 'string' ? sp.source : undefined,
    utmSource: typeof sp.utm_source === 'string' ? sp.utm_source : undefined,
    utmMedium: typeof sp.utm_medium === 'string' ? sp.utm_medium : undefined,
    utmCampaign: typeof sp.utm_campaign === 'string' ? sp.utm_campaign : undefined,
  };
  const embedded = useEmbedded();

  const [calendar, setCalendar] = useState<PublicCalendar | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [step, setStep] = useState<'contact' | 'validated' | 'slot' | 'rejected' | 'confirmed'>('contact');
  const [leadId, setLeadId] = useState<string | null>(null);
  const [bookedAt, setBookedAt] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const confirmLock = useRef(false);
  const [slotsVersion, setSlotsVersion] = useState(0);
  const [chosenTimezone, setChosenTimezone] = useState<string | null>(null);

  const [contact, setContact] = useState({ first_name: '', last_name: '', email: '', phone: '' });
  const [answers, setAnswers] = useState<Record<string, string | string[]>>({});

  useEffect(() => {
    fetch(`${API}/api/book/${slug}`, { cache: 'no-store' })
      .then(async (res) => {
        if (res.status === 404) { setError('Calendrier introuvable'); return; }
        if (res.status === 410 || !res.ok) { setError('Ce calendrier n\'est plus disponible'); return; }
        setCalendar(await res.json());
      })
      .catch(() => setError('Impossible de charger le calendrier'))
      .finally(() => setLoading(false));
  }, [slug]);

  useEffect(() => {
    if (step !== 'validated') return;
    const timer = setTimeout(() => setStep('slot'), VALIDATED_MS);
    return () => clearTimeout(timer);
  }, [step]);

  async function handleSubmitForm(e: React.FormEvent) {
    e.preventDefault();
    if (!calendar || submitting) return;
    setSubmitting(true);

    const questionAnswers = calendar.questions.map((q) => ({
      questionId: q.id,
      value: answers[q.id] ?? '',
    }));

    try {
      const res = await fetch(`${API}/api/book/${slug}/qualify`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...contact, answers: questionAnswers, ...trackingParams }),
      });
      if (!res.ok) { toast.error(await submitErrorMessage(res)); return; }
      const data: QualifyResponse = await res.json();
      setLeadId(data.leadId);
      setStep(data.qualified ? 'validated' : 'rejected');
    } catch {
      toast.error('Erreur réseau');
    } finally {
      setSubmitting(false);
    }
  }

  async function handleConfirm(slot: Slot, timezone: string) {
    // Le verrou agit dès le premier clic, avant même que le bouton se grise
    if (!leadId || confirmLock.current) return;
    confirmLock.current = true;
    setConfirming(true);
    try {
      const res = await fetch(`${API}/api/book/${slug}/confirm`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ leadId, startsAt: slot.startsAt, endsAt: slot.endsAt, timezone }),
      });
      if (res.status === 409) {
        toast.error('Ce créneau n’est plus disponible. Choisissez-en un autre.');
        // Recharge les créneaux : celui-ci disparaît de la liste
        setSlotsVersion((v) => v + 1);
        return;
      }
      if (!res.ok) { toast.error('Erreur lors de la confirmation'); return; }
      setBookedAt(slot.startsAt);
      setStep('confirmed');
    } catch {
      toast.error('Erreur réseau');
    } finally {
      confirmLock.current = false;
      setConfirming(false);
    }
  }

  if (loading) {
    return (
      <div className="flex min-h-screen items-center justify-center p-4">
        <Skeleton className="h-96 w-full max-w-lg" />
      </div>
    );
  }

  if (error || !calendar) {
    return (
      <div className="flex min-h-screen flex-col items-center justify-center gap-3 p-4 text-center">
        <CalendarCheck className="size-8 text-muted-foreground" />
        <p className="text-lg font-semibold">{error}</p>
      </div>
    );
  }

  if (step === 'rejected') {
    return (
      <div className="flex min-h-screen flex-col items-center justify-center gap-3 p-4 text-center">
        <CalendarCheck className="mx-auto size-8 text-muted-foreground" />
        <h2 className="text-lg font-semibold">Aucun créneau disponible</h2>
        <p className="max-w-xs text-sm text-muted-foreground">
          Aucun créneau n&apos;est disponible pour le moment. Nous vous recontacterons si un créneau se libère.
        </p>
      </div>
    );
  }

  const timezone = chosenTimezone ?? deviceTimezone(calendar.timezone);

  if (step === 'confirmed' && bookedAt) {
    return (
      <div role="status" className="flex min-h-screen flex-col items-center justify-center gap-5 p-4 text-center">
        <CheckCircle2 className="size-16 animate-in zoom-in-50 fade-in text-green-600 duration-300 motion-reduce:animate-none" />
        <div className="max-w-sm space-y-1.5">
          <h1 className="text-xl font-semibold">RDV confirmé !</h1>
          <p className="text-lg font-medium first-letter:uppercase">
            {longDayIn(bookedAt, timezone)} à {timeIn(bookedAt, timezone)}
          </p>
          <p className="text-sm text-muted-foreground">Heure de {timezoneLabel(timezone, new Date(bookedAt))}</p>
          <p className="text-sm text-muted-foreground">
            Confirmation envoyée à <strong>{contact.email}</strong>
          </p>
        </div>
        {!embedded && <p className="text-xs text-muted-foreground">Powered by I-Opened</p>}
      </div>
    );
  }

  // ─── Une étape à la fois : coordonnées, validation, jour, puis horaire ────

  return (
    <div className={cn('flex min-h-screen flex-col items-center gap-3', embedded ? 'bg-card' : 'p-2 md:justify-center md:p-4')}>
      <div className={cn('w-full bg-card p-4', embedded ? 'max-w-xl' : 'max-w-lg rounded-xl border shadow-sm md:p-6')}>
        {step === 'contact' && (
          <form onSubmit={handleSubmitForm} className="space-y-4">
            <div>
              <div className="flex items-baseline justify-between gap-3">
                <h1 className="text-lg font-semibold">{calendar.name}</h1>
                <span className="flex shrink-0 items-center gap-1 text-sm text-muted-foreground">
                  <Clock className="size-3.5" /> {calendar.slotDuration} min
                </span>
              </div>
              {calendar.description && <p className="mt-1 text-sm text-muted-foreground">{calendar.description}</p>}
            </div>

            <div className="grid grid-cols-2 gap-3">
              {CONTACT_FIELDS.map((field) => (
                <div key={field.name} className={cn('space-y-1', !field.half && 'col-span-2')}>
                  <Label htmlFor={field.name} className="text-sm">{field.label} *</Label>
                  <Input
                    id={field.name} type={field.type} autoComplete={field.autoComplete} required
                    className="h-11 text-base"
                    value={contact[field.name]}
                    onChange={(e) => setContact((p) => ({ ...p, [field.name]: e.target.value }))}
                  />
                </div>
              ))}
            </div>

            {calendar.questions.map((q) => (
              <div key={q.id} role={q.type.endsWith('_choice') ? 'group' : undefined} aria-labelledby={q.type.endsWith('_choice') ? `label-${q.id}` : undefined} className="space-y-1">
                <Label id={`label-${q.id}`} htmlFor={`q-${q.id}`} className="text-sm leading-snug">
                  {q.label}{q.required && ' *'}
                </Label>
                {(q.type === 'text' || q.type === 'number') && (
                  <Input
                    id={`q-${q.id}`} type={q.type} required={q.required}
                    className="h-11 text-base"
                    value={(answers[q.id] as string) ?? ''}
                    onChange={(e) => setAnswers((p) => ({ ...p, [q.id]: e.target.value }))}
                  />
                )}
                {q.type === 'single_choice' && q.options?.map((opt) => (
                  <label key={opt} className="flex min-h-10 cursor-pointer items-center gap-3 rounded-md border px-3 text-sm has-checked:border-primary has-checked:bg-primary/10">
                    <input
                      type="radio" name={`q_${q.id}`} value={opt} className="accent-primary"
                      checked={answers[q.id] === opt}
                      onChange={() => setAnswers((p) => ({ ...p, [q.id]: opt }))}
                      required={q.required}
                    />
                    {opt}
                  </label>
                ))}
                {q.type === 'multiple_choice' && q.options?.map((opt) => (
                  <label key={opt} className="flex min-h-10 cursor-pointer items-center gap-3 rounded-md border px-3 text-sm has-checked:border-primary has-checked:bg-primary/10">
                    <input
                      type="checkbox" value={opt} className="accent-primary"
                      checked={((answers[q.id] as string[]) ?? []).includes(opt)}
                      onChange={(e) => {
                        const current = (answers[q.id] as string[]) ?? [];
                        setAnswers((p) => ({
                          ...p,
                          [q.id]: e.target.checked ? [...current, opt] : current.filter((v) => v !== opt),
                        }));
                      }}
                    />
                    {opt}
                  </label>
                ))}
              </div>
            ))}

            <Button type="submit" className="h-12 w-full text-base" disabled={submitting}>
              {submitting ? <><Loader2 className="size-4 animate-spin" /> Vérification…</> : 'Choisir un créneau'}
            </Button>
          </form>
        )}

        {step === 'validated' && (
          <div role="status" className="flex flex-col items-center gap-3 py-24 text-center">
            <CheckCircle2 className="size-16 animate-in zoom-in-50 fade-in text-green-600 duration-300 motion-reduce:animate-none" />
            <p className="text-lg font-semibold">C’est noté, {contact.first_name.trim()}</p>
            <p className="text-muted-foreground">Choisissez maintenant votre créneau.</p>
          </div>
        )}

        {step === 'slot' && (
          <SlotPicker
            slotsUrl={`${API}/api/book/${slug}/slots?leadId=${leadId}`}
            ownerTimezone={calendar.timezone}
            timezone={timezone}
            onTimezoneChange={setChosenTimezone}
            confirming={confirming}
            version={slotsVersion}
            onConfirm={(slot) => handleConfirm(slot, timezone)}
          />
        )}
      </div>

      {!embedded && <p className="text-xs text-muted-foreground">Powered by I-Opened</p>}
    </div>
  );
}
