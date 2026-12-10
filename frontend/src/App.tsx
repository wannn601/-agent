import { Navigate, Route, Routes, useLocation } from 'react-router-dom';
import type { ReactNode } from 'react';
import Layout from './components/Layout';
import { getToken } from './api';
import Login from './pages/Login';
import DatasetList from './pages/DatasetList';
import DatasetDetail from './pages/DatasetDetail';
import Analysis from './pages/Analysis';
import Eval from './pages/Eval';

function RequireAuth({ children }: { children: ReactNode }) {
  const location = useLocation();
  if (!getToken()) {
    return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  }
  return <Layout>{children}</Layout>;
}

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route
        path="/datasets"
        element={
          <RequireAuth>
            <DatasetList />
          </RequireAuth>
        }
      />
      <Route
        path="/datasets/:id"
        element={
          <RequireAuth>
            <DatasetDetail />
          </RequireAuth>
        }
      />
      <Route
        path="/analysis/:datasetId"
        element={
          <RequireAuth>
            <Analysis />
          </RequireAuth>
        }
      />
      <Route
        path="/eval/:datasetId"
        element={
          <RequireAuth>
            <Eval />
          </RequireAuth>
        }
      />
      <Route path="*" element={<Navigate to="/datasets" replace />} />
    </Routes>
  );
}
