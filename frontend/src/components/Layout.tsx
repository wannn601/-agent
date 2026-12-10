import { useEffect, useState, type ReactNode } from 'react';
import { NavLink, useNavigate } from 'react-router-dom';
import { api } from '../api';

export default function Layout({ children }: { children: ReactNode }) {
  const [email, setEmail] = useState('');
  const navigate = useNavigate();

  useEffect(() => {
    api
      .me()
      .then((user) => setEmail(user.email))
      .catch(() => undefined);
  }, []);

  const logout = () => {
    api.logout();
    navigate('/login', { replace: true });
  };

  return (
    <div className="flex min-h-full flex-col">
      <header className="sticky top-0 z-10 border-b border-neutral-200 bg-white/90 backdrop-blur">
        <div className="mx-auto flex h-14 w-full max-w-[1400px] items-center justify-between px-4">
          <div className="flex items-center gap-6">
            <NavLink to="/datasets" className="text-base font-semibold text-neutral-900">
              数据分析 Agent
            </NavLink>
            <nav className="flex items-center gap-4 text-sm">
              <NavLink
                to="/datasets"
                className={({ isActive }) =>
                  isActive ? 'font-medium text-accent-600' : 'text-neutral-500 hover:text-neutral-800'
                }
              >
                数据集
              </NavLink>
            </nav>
          </div>
          <div className="flex items-center gap-3 text-sm text-neutral-500">
            <span className="hidden sm:inline">{email}</span>
            <button type="button" className="btn-ghost" onClick={logout}>
              退出
            </button>
          </div>
        </div>
      </header>
      <main className="mx-auto w-full max-w-[1400px] flex-1 px-4 py-6">{children}</main>
      <footer className="border-t border-neutral-200 py-4 text-center text-xs text-neutral-400">
        数据分析 Agent · 分析结果仅供参考
      </footer>
    </div>
  );
}
