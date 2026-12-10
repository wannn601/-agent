import { useState } from 'react';

interface DataTableProps {
  columns: string[];
  rows: (string | number | null)[][];
  columnTypes?: string[];
  initRows?: number;
  emptyText?: string;
}

export default function DataTable({
  columns,
  rows,
  columnTypes,
  initRows = 20,
  emptyText = '暂无数据',
}: DataTableProps) {
  const [expanded, setExpanded] = useState(false);
  const visible = expanded ? rows : rows.slice(0, initRows);

  if (columns.length === 0) {
    return <p className="px-1 py-2 text-xs text-neutral-400">{emptyText}</p>;
  }

  return (
    <div>
      <div className="overflow-x-auto rounded-lg border border-neutral-200">
        <table className="min-w-full text-xs">
          <thead>
            <tr className="bg-neutral-50">
              {columns.map((column, index) => (
                <th
                  key={`${column}-${index}`}
                  className="whitespace-nowrap border-b border-neutral-200 px-3 py-2 text-left font-medium text-neutral-600"
                >
                  {column}
                  {columnTypes && columnTypes[index] ? (
                    <span className="ml-1 text-[10px] font-normal text-neutral-400">
                      {columnTypes[index]}
                    </span>
                  ) : null}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {visible.map((row, rowIndex) => (
              <tr key={rowIndex} className="border-b border-neutral-100 last:border-0">
                {row.map((cell, cellIndex) => (
                  <td key={cellIndex} className="whitespace-nowrap px-3 py-1.5 text-neutral-700">
                    {cell === null ? <span className="text-neutral-300">NULL</span> : String(cell)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="mt-2 flex items-center justify-between text-xs text-neutral-400">
        <span>
          共 {rows.length} 行
          {rows.length > initRows && !expanded ? `，当前显示前 ${initRows} 行` : ''}
        </span>
        {rows.length > initRows ? (
          <button
            type="button"
            className="text-accent-600 hover:text-accent-700"
            onClick={() => setExpanded(!expanded)}
          >
            {expanded ? '收起' : '展开全部'}
          </button>
        ) : null}
      </div>
    </div>
  );
}
