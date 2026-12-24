import { useEffect, useRef } from 'react'
import {
  createChart,
  CandlestickSeries,
  HistogramSeries,
  CrosshairMode,
  type IChartApi,
  type ISeriesApi,
  type CandlestickData,
  type HistogramData,
} from 'lightweight-charts'
import { useChartTheme } from '@/lib/theme'
import { isCandleBullish, isFlatBearishCandle } from '@/lib/chart-types'

export interface OHLC {
  date: string
  open: number
  high: number
  low: number
  close: number
  volume?: number
}

export function fmtBigNum(v: number): string {
  if (v >= 1_000_000_000_000) return `${(v / 1_000_000_000_000).toFixed(2)}万亿`
  if (v >= 100_000_000) return `${(v / 100_000_000).toFixed(2)}亿`
  if (v >= 10_000) return `${(v / 10_000).toFixed(0)}万`
  return v.toFixed(0)
}

// 序列颜色 (双主题通用); 画布文字/网格/边框主题相关色走 ChartTheme
const THEME = {
  background: 'transparent',
}

interface Props {
  data: OHLC[]
  height?: number
}

export function CandlestickChart({ data, height = 480 }: Props) {
  const containerRef = useRef<HTMLDivElement>(null)
  const chartRef = useRef<IChartApi | null>(null)
  const candleRef = useRef<ISeriesApi<'Candlestick'> | null>(null)
  const volRef = useRef<ISeriesApi<'Histogram'> | null>(null)
  const ct = useChartTheme()
  const ctRef = useRef(ct)
  ctRef.current = ct

  // 主题切换: 无需重建 chart, applyOptions 即时生效
  useEffect(() => {
    chartRef.current?.applyOptions({
      layout: { textColor: ct.text },
      grid: { vertLines: { color: ct.grid }, horzLines: { color: ct.grid } },
      rightPriceScale: { borderColor: ct.border },
      timeScale: { borderColor: ct.border },
    })
    // 涨跌色随 colorMode 变化, applyOptions 即时更新蜡烛颜色
    candleRef.current?.applyOptions({
      upColor: ct.bull,
      downColor: ct.bear,
      borderUpColor: ct.bull,
      borderDownColor: ct.bear,
      wickUpColor: ct.bull,
      wickDownColor: ct.bear,
    })
    // 成交量颜色需重新 setData 更新
    if (volRef.current && data.length > 0) {
      volRef.current.setData(
        data.map(d => ({
          time: d.date as any,
          value: d.volume ?? 0,
          color: d.close >= d.open ? ct.bullAlpha(0.4) : ct.bearAlpha(0.4),
        })) as HistogramData[],
      )
    }
  }, [ct, data])

  useEffect(() => {
    if (!containerRef.current) return
    const el = containerRef.current

    const chart = createChart(el, {
      width: el.clientWidth,
      height,
      layout: {
        // 保留 TradingView 归属链接。
        attributionLogo: true,
        background: { color: THEME.background },
        textColor: ctRef.current.text,
        fontFamily: 'JetBrains Mono, monospace',
        fontSize: 11,
      },
      grid: {
        vertLines: { color: ctRef.current.grid },
        horzLines: { color: ctRef.current.grid },
      },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: { labelVisible: false },
        horzLine: { labelVisible: false },
      },
      rightPriceScale: { borderColor: ctRef.current.border },
      timeScale: {
        borderColor: ctRef.current.border,
        timeVisible: false,
        secondsVisible: false,
      },
    })

    // Candlestick — occupies top 80% via default price scale
    const candle = chart.addSeries(CandlestickSeries, {
      upColor: ctRef.current.bull,
      downColor: ctRef.current.bear,
      borderUpColor: ctRef.current.bull,
      borderDownColor: ctRef.current.bear,
      wickUpColor: ctRef.current.bull,
      wickDownColor: ctRef.current.bear,
      lastValueVisible: false,
      priceLineVisible: false,
    })

    // Volume — separate price scale, squeezed to bottom 20%
    const volume = chart.addSeries(HistogramSeries, {
      priceFormat: { type: 'volume' },
      priceScaleId: 'volume',
      lastValueVisible: false,
      priceLineVisible: false,
    })
    chart.priceScale('volume').applyOptions({
      scaleMargins: { top: 0.8, bottom: 0 },
    })

    chartRef.current = chart
    candleRef.current = candle
    volRef.current = volume

    const ro = new ResizeObserver(() => {
      chart.applyOptions({ width: el.clientWidth })
    })
    ro.observe(el)

    return () => {
      ro.disconnect()
      chart.remove()
      chartRef.current = null
      candleRef.current = null
      volRef.current = null
    }
  }, [height])

  useEffect(() => {
    if (!chartRef.current || !candleRef.current || !volRef.current || data.length === 0) return

    candleRef.current.setData(
      data.map((d, index) => ({
        time: d.date as any,
        open: d.open,
        high: d.high,
        low: d.low,
        close: d.close,
        ...(isFlatBearishCandle(d, data[index - 1]?.close)
          ? { color: ctRef.current.bear, borderColor: ctRef.current.bear, wickColor: ctRef.current.bear }
          : {}),
      })) as CandlestickData[],
    )

    volRef.current.setData(
      data.map((d, index) => ({
        time: d.date as any,
        value: d.volume ?? 0,
        color: isCandleBullish(d, data[index - 1]?.close)
          ? ctRef.current.bullAlpha(0.4)
          : ctRef.current.bearAlpha(0.4),
      })) as HistogramData[],
    )

    const ts = chartRef.current.timeScale()
    if (data.length > 60) {
      const startIdx = data.length - 60
      ts.setVisibleRange({
        from: data[startIdx].date as any,
        to: data[data.length - 1].date as any,
      })
    } else {
      ts.fitContent()
    }
  }, [data])

  return <div ref={containerRef} className="w-full" style={{ height }} />
}
