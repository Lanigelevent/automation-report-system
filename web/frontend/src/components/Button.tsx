import { forwardRef, type ButtonHTMLAttributes, type ReactNode } from 'react'

/* --------------------------------------------------------------------------- */
/* 按钮                                                                          */
/* --------------------------------------------------------------------------- */
type Variant = 'primary' | 'ghost' | 'quiet' | 'danger'

interface BtnProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant
  block?: boolean
  icon?: ReactNode
}

export const Button = forwardRef<HTMLButtonElement, BtnProps>(function Button(
  { variant = 'quiet', block, icon, children, className = '', ...rest }, ref,
) {
  const cls = ['btn', variant === 'primary' ? 'btn-primary' : `btn-${variant}`, block ? 'btn-block' : '', className]
    .filter(Boolean)
    .join(' ')
  return (
    <button ref={ref} className={cls} {...rest}>
      {icon}
      {children}
    </button>
  )
})
