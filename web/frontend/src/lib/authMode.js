// Compose builds the workstation profile explicitly. The ordinary build uses hosted sign-in.
export const LOCAL_WORKSPACE = import.meta.env.MODE === 'workstation'
  || (import.meta.env.CAD_DEV_SERVER && import.meta.env.DEV && import.meta.env.VITE_DEV_AUTH === '1');
