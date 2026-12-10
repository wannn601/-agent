import ReactECharts from 'echarts-for-react';

interface ChartViewProps {
  title: string;
  option: Record<string, any>;
}

export default function ChartView({ title, option }: ChartViewProps) {
  return (
    <div className="card p-3">
      <h4 className="mb-2 text-sm font-medium text-neutral-800">{title}</h4>
      <ReactECharts
        option={option}
        notMerge
        lazyUpdate
        style={{ height: 300, width: '100%' }}
      />
    </div>
  );
}
