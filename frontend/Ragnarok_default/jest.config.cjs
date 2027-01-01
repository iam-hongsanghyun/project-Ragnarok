/** Jest 29 configuration (replaces CRA react-scripts test) using ts-jest (isolatedModules). */
module.exports = {
  // The first test that asks the register for what the functions offer loads their files too; with an empty cache that is more than the usual 5 s.
  testTimeout: 30_000,
  testEnvironment: 'jsdom',
  testEnvironmentOptions: {
    customExportConditions: ['node', 'node-addons'],
  },
  roots: ['<rootDir>/src'],
  moduleDirectories: ['node_modules', '<rootDir>/src'],
  setupFiles: ['<rootDir>/jest.polyfills.cjs'],
  setupFilesAfterEnv: ['<rootDir>/src/setupTests.ts'],
  testMatch: ['<rootDir>/src/**/*.{spec,test}.{ts,tsx,js,jsx}'],
  transform: {
    '^.+\\.(t|j)sx?$': [
      'ts-jest',
      {
        diagnostics: false,
        tsconfig: {
          jsx: 'react-jsx',
          module: 'commonjs',
          moduleResolution: 'node',
          esModuleInterop: true,
          allowSyntheticDefaultImports: true,
          target: 'ES2020',
          isolatedModules: true,
        },
      },
    ],
  },
  moduleNameMapper: {
    '\\.(css|less|scss|sass)$': 'identity-obj-proxy',
    '^(react-leaflet|echarts/.+)$': '<rootDir>/src/app/testing/noDrawing.js',
  },
  transformIgnorePatterns: ['/node_modules/'],
};
