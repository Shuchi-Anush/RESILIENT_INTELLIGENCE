import nextConfig from 'eslint-config-next';

export default [
  ...nextConfig,
  {
    ignores: ['tmp/**'],
  },
  {
    rules: {
      // Allow unknown record types in DTOs
      '@typescript-eslint/no-explicit-any': 'off',
    },
  },
];
