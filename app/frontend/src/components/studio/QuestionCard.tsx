import { HelpCircle } from 'lucide-react';
import { useState } from 'react';
import type { AgentQuestion } from '@/lib/studio';
import { cn } from '@/lib/utils';

interface QuestionCardProps {
  questions: AgentQuestion[];
  disabled?: boolean;
  onSubmit: (answers: Record<string, string>) => void;
}

/**
 * 问题卡：Agent 向用户追问缺失信息。
 * 每个问题都必须作答才能提交；提交后由页面把问答拼回需求并继续计划阶段。
 */
export function QuestionCard({ questions, disabled = false, onSubmit }: QuestionCardProps) {
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const complete = questions.every(question => (answers[question.id] ?? '').trim().length > 0);

  return (
    <section
      aria-label="问题卡"
      className="rise-in rounded-[8px] border border-[#E7D7C3] bg-[#FCF8F2] px-3 py-2.5"
    >
      <div className="flex items-center gap-1.5">
        <HelpCircle className="h-3.5 w-3.5 shrink-0 text-brand-ink" strokeWidth={2} />
        <p className="text-[12.5px] font-medium text-ink">Agent 需要确认几个信息</p>
      </div>
      <div className="mt-2 space-y-2.5">
        {questions.map(question => (
          <div key={question.id}>
            <p className="text-[12.5px] leading-[1.6] text-ink">{question.prompt}</p>
            {question.options.length > 0 && (
              <div className="mt-1 flex flex-wrap gap-1.5">
                {question.options.map(option => (
                  <button
                    key={option}
                    type="button"
                    disabled={disabled}
                    aria-pressed={answers[question.id] === option}
                    onClick={() =>
                      setAnswers(previous => ({ ...previous, [question.id]: option }))
                    }
                    className={cn(
                      'rounded border px-2 py-0.5 text-[11.5px] transition-colors disabled:opacity-60',
                      answers[question.id] === option
                        ? 'border-brand bg-brand-soft text-brand-ink'
                        : 'border-line bg-paper text-ink-soft'
                    )}
                  >
                    {option}
                  </button>
                ))}
              </div>
            )}
            <input
              value={answers[question.id] ?? ''}
              onChange={event =>
                setAnswers(previous => ({ ...previous, [question.id]: event.target.value }))
              }
              disabled={disabled}
              aria-label={question.prompt}
              placeholder="输入补充信息"
              className="mt-1 w-full rounded-md border border-line-strong bg-paper px-2 py-1.5 text-[12.5px] text-ink outline-none transition-colors placeholder:text-ink-faint focus:border-ink-faint disabled:opacity-60"
            />
          </div>
        ))}
      </div>
      <button
        type="button"
        disabled={disabled || !complete}
        onClick={() => onSubmit(answers)}
        className="mt-2 inline-flex h-8 items-center rounded-md bg-brand px-3 text-[12px] font-medium text-white transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50"
      >
        提交补充信息
      </button>
    </section>
  );
}
