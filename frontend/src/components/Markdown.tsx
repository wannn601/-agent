import type { ReactNode } from 'react';

function inline(text: string, keyPrefix: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  const pattern = /(\*\*[^*]+\*\*|`[^`]+`)/g;
  let last = 0;
  let counter = 0;
  let match: RegExpExecArray | null = pattern.exec(text);
  while (match !== null) {
    if (match.index > last) {
      nodes.push(text.slice(last, match.index));
    }
    const token = match[0];
    if (token.startsWith('**')) {
      nodes.push(
        <strong key={`${keyPrefix}-b-${counter}`} className="font-semibold text-neutral-900">
          {token.slice(2, -2)}
        </strong>,
      );
    } else {
      nodes.push(
        <code
          key={`${keyPrefix}-c-${counter}`}
          className="rounded bg-neutral-100 px-1 py-0.5 font-mono text-[12px] text-neutral-700"
        >
          {token.slice(1, -1)}
        </code>,
      );
    }
    counter += 1;
    last = match.index + token.length;
    match = pattern.exec(text);
  }
  if (last < text.length) {
    nodes.push(text.slice(last));
  }
  return nodes;
}

function splitRow(line: string): string[] {
  return line
    .trim()
    .replace(/^\|/, '')
    .replace(/\|$/, '')
    .split('|')
    .map((cell) => cell.trim());
}

export default function Markdown({ content }: { content: string }) {
  const lines = (content || '').replace(/\r\n/g, '\n').split('\n');
  const blocks: ReactNode[] = [];
  let index = 0;
  let key = 0;

  while (index < lines.length) {
    const line = lines[index];
    const trimmed = line.trim();

    if (trimmed.startsWith('```')) {
      const code: string[] = [];
      index += 1;
      while (index < lines.length && !lines[index].trim().startsWith('```')) {
        code.push(lines[index]);
        index += 1;
      }
      index += 1;
      blocks.push(
        <pre
          key={`block-${key++}`}
          className="my-2 overflow-x-auto rounded-lg bg-neutral-900 p-3 text-xs leading-6 text-neutral-100"
        >
          <code>{code.join('\n')}</code>
        </pre>,
      );
      continue;
    }

    if (
      /^\|.*\|$/.test(trimmed) &&
      index + 1 < lines.length &&
      /^\|[\s:|-]+\|$/.test(lines[index + 1].trim())
    ) {
      const header = splitRow(trimmed);
      index += 2;
      const rows: string[][] = [];
      while (index < lines.length && /^\|.*\|$/.test(lines[index].trim())) {
        rows.push(splitRow(lines[index]));
        index += 1;
      }
      blocks.push(
        <div key={`block-${key++}`} className="my-3 overflow-x-auto rounded-lg border border-neutral-200">
          <table className="min-w-full text-xs">
            <thead>
              <tr className="bg-neutral-50">
                {header.map((cell, cellIndex) => (
                  <th key={cellIndex} className="border-b border-neutral-200 px-3 py-2 text-left font-medium text-neutral-600">
                    {cell}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row, rowIndex) => (
                <tr key={rowIndex} className="border-b border-neutral-100 last:border-0">
                  {row.map((cell, cellIndex) => (
                    <td key={cellIndex} className="px-3 py-1.5 text-neutral-700">
                      {inline(cell, `cell-${rowIndex}-${cellIndex}`)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>,
      );
      continue;
    }

    const heading = /^(#{1,4})\s+(.*)$/.exec(trimmed);
    if (heading) {
      const level = heading[1].length;
      const text = heading[2];
      const className =
        level === 1
          ? 'mt-4 mb-2 text-lg font-semibold text-neutral-900'
          : level === 2
            ? 'mt-4 mb-2 text-base font-semibold text-neutral-900'
            : 'mt-3 mb-1 text-sm font-semibold text-neutral-800';
      blocks.push(
        <p key={`block-${key++}`} className={className}>
          {inline(text, `h-${key}`)}
        </p>,
      );
      index += 1;
      continue;
    }

    if (/^[-*]\s+/.test(trimmed)) {
      const items: string[] = [];
      while (index < lines.length && /^\s*[-*]\s+/.test(lines[index])) {
        items.push(lines[index].replace(/^\s*[-*]\s+/, ''));
        index += 1;
      }
      blocks.push(
        <ul key={`block-${key++}`} className="my-2 list-disc space-y-1 pl-5 text-sm leading-6 text-neutral-700">
          {items.map((item, itemIndex) => (
            <li key={itemIndex}>{inline(item, `li-${itemIndex}`)}</li>
          ))}
        </ul>,
      );
      continue;
    }

    if (/^\d+[.)]\s+/.test(trimmed)) {
      const items: string[] = [];
      while (index < lines.length && /^\s*\d+[.)]\s+/.test(lines[index])) {
        items.push(lines[index].replace(/^\s*\d+[.)]\s+/, ''));
        index += 1;
      }
      blocks.push(
        <ol key={`block-${key++}`} className="my-2 list-decimal space-y-1 pl-5 text-sm leading-6 text-neutral-700">
          {items.map((item, itemIndex) => (
            <li key={itemIndex}>{inline(item, `ol-${itemIndex}`)}</li>
          ))}
        </ol>,
      );
      continue;
    }

    if (/^>\s?/.test(trimmed)) {
      const quote: string[] = [];
      while (index < lines.length && /^>\s?/.test(lines[index].trim())) {
        quote.push(lines[index].trim().replace(/^>\s?/, ''));
        index += 1;
      }
      blocks.push(
        <blockquote
          key={`block-${key++}`}
          className="my-2 border-l-2 border-neutral-300 pl-3 text-sm text-neutral-500"
        >
          {inline(quote.join(' '), `q-${key}`)}
        </blockquote>,
      );
      continue;
    }

    if (trimmed === '') {
      index += 1;
      continue;
    }

    const paragraph: string[] = [];
    while (
      index < lines.length &&
      lines[index].trim() !== '' &&
      !/^```|^#{1,4}\s|^\s*[-*]\s+|^\s*\d+[.)]\s+|^>|^\|.*\|$/.test(lines[index].trim())
    ) {
      paragraph.push(lines[index].trim());
      index += 1;
    }
    blocks.push(
      <p key={`block-${key++}`} className="my-2 text-sm leading-7 text-neutral-700">
        {inline(paragraph.join(' '), `p-${key}`)}
      </p>,
    );
  }

  return <div>{blocks}</div>;
}
